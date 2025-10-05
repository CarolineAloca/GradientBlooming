import os
import glob
import json
from typing import List, Dict, Any, Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import time
try:
    import requests
except Exception:
    requests = None


ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROCESSED_DIR = os.path.join(ROOT_DIR, "data", "processed")
INDICES_DIR = os.path.join(PROCESSED_DIR, "indices")
ML_DIR = os.path.join(PROCESSED_DIR, "ml_models")


app = FastAPI(title="Blooming Detection API", version="1.0.0")

# Enable CORS for local dev and simple deploys
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Serve processed data as static so the frontend can fetch GeoTIFFs and images directly
if os.path.isdir(PROCESSED_DIR):
    app.mount("/static", StaticFiles(directory=PROCESSED_DIR), name="static")


@app.get("/api/health")
def health() -> Dict[str, Any]:
    return {"status": "ok"}


@app.get("/api/model/metadata")
def get_model_metadata() -> Dict[str, Any]:
    metadata_path = os.path.join(ML_DIR, "model_metadata.json")
    if not os.path.exists(metadata_path):
        raise HTTPException(status_code=404, detail="model_metadata.json not found")
    try:
        with open(metadata_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to read metadata: {exc}")


@app.get("/api/rasters")
def list_rasters() -> Dict[str, Any]:
    if not os.path.isdir(INDICES_DIR):
        return {"count": 0, "items": []}

    # List GeoTIFFs from indices and selected processed outputs
    tifs: List[str] = []
    tifs.extend(glob.glob(os.path.join(INDICES_DIR, "*.tif")))

    items = []
    for path in sorted(tifs):
        rel_path = os.path.relpath(path, PROCESSED_DIR).replace("\\", "/")
        items.append({
            "name": os.path.basename(path),
            "path": f"/static/{rel_path}",
        })
    return {"count": len(items), "items": items}


# Convenience endpoint: basic info about available outputs
@app.get("/api/outputs")
def list_outputs() -> Dict[str, Any]:
    outputs: Dict[str, Any] = {
        "ml_models": [],
        "plots": [],
        "csv": [],
    }

    if os.path.isdir(ML_DIR):
        for f in ["model_metadata.json", "feature_importance.csv", "xgboost_model_results.png"]:
            full = os.path.join(ML_DIR, f)
            if os.path.exists(full):
                outputs["ml_models"].append(f"/static/ml_models/{f}")

    # Common plot and CSV outputs in processed root
    for f in ["blooming_time_series.png", "blooming_time_series.csv", "blooming_changes.csv"]:
        full = os.path.join(PROCESSED_DIR, f)
        if os.path.exists(full):
            outputs["plots" if f.endswith(".png") else "csv"].append(f"/static/{f}")

    return outputs


# ---------- Generative (lightweight) helpers ----------

def _load_json(path: str) -> Optional[Dict[str, Any]]:
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


NARRATIVES_PATH = os.path.join(PROCESSED_DIR, "leaflet", "narratives.json")
TIMESERIES_PATH = os.path.join(PROCESSED_DIR, "leaflet", "timeseries.json")
MODEL_SUMMARY_PATH = os.path.join(PROCESSED_DIR, "leaflet", "model_summary.json")
BLOOMING_ANALYSIS_PATH = os.path.join(PROCESSED_DIR, "mux_blooming", "blooming_analysis.json")
CHANGES_GEOJSON_PATH = os.path.join(PROCESSED_DIR, "leaflet", "blooming_changes.geojson")
POLLEN_GEOJSON_PATH = os.path.join(PROCESSED_DIR, "pollen", "risk.geojson")


class CaptionRequest(BaseModel):
    date: Optional[str] = None
    mean_nir: Optional[float] = None
    std_nir: Optional[float] = None
    high_veg_percent: Optional[float] = None
    medium_veg_percent: Optional[float] = None
    low_veg_percent: Optional[float] = None
    lat: Optional[float] = None
    lon: Optional[float] = None


@app.post("/api/caption")
def caption_feature(req: CaptionRequest) -> Dict[str, Any]:
    parts: List[str] = []
    if req.date:
        parts.append(f"Date {req.date}")
    if req.mean_nir is not None and req.std_nir is not None:
        parts.append(f"NIR mean {req.mean_nir:.2f} (Â±{req.std_nir:.2f})")
    if req.high_veg_percent is not None:
        parts.append(f"high veg {req.high_veg_percent:.1f}%")
    if req.medium_veg_percent is not None:
        parts.append(f"medium veg {req.medium_veg_percent:.1f}%")
    if req.low_veg_percent is not None:
        parts.append(f"low veg {req.low_veg_percent:.1f}%")
    if req.lat is not None and req.lon is not None:
        parts.append(f"at ({req.lat:.4f}, {req.lon:.4f})")

    text = ", ".join(parts) if parts else "Blooming context not provided."
    return {"caption": text}


class AskRequest(BaseModel):
    question: str
    date: Optional[str] = None
    mode: Optional[str] = None  # 'scientist' | 'farmer' | 'common'


@app.post("/api/ask")
def ask_model(req: AskRequest) -> Dict[str, Any]:
    """Simple grounded Q/A without external LLM: stitches info from local files."""
    model = _load_json(MODEL_SUMMARY_PATH) or {}
    ts = _load_json(TIMESERIES_PATH) or {}
    narratives = _load_json(NARRATIVES_PATH) or {}
    blooming = _load_json(BLOOMING_ANALYSIS_PATH) or {}
    # Load pollen risk from GeoJSON (fallback: empty)
    pollen: Dict[str, Any] = {}
    if os.path.exists(POLLEN_GEOJSON_PATH):
        try:
            with open(POLLEN_GEOJSON_PATH, 'r', encoding='utf-8') as f:
                gj = json.load(f)
            dates: List[str] = []
            risks: List[float] = []
            # Optional extras if present
            hv_list: List[float] = []
            stress_list: List[float] = []
            for feat in gj.get('features', []):
                props = feat.get('properties', {})
                d = (props.get('date') or '').replace('-', '')
                dates.append(d)
                try:
                    risks.append(float(props.get('risk')))
                except Exception:
                    risks.append(float('nan'))
                # Optional: carry through if present
                try:
                    hv_list.append(float(props.get('high_veg_percent')))
                except Exception:
                    hv_list.append(float('nan'))
                try:
                    stress_list.append(float(props.get('risk_stress')))
                except Exception:
                    stress_list.append(float('nan'))
            pollen = { 'date': dates, 'pollen_risk': risks, 'high_veg_percent': hv_list, 'risk_stress': stress_list }
        except Exception:
            pollen = {}

    q_lower = (req.question or "").lower()
    answer_parts: List[str] = []

    # Utility: parse YYYYMMDD date from question if not provided explicitly
    import re
    if not req.date:
        m = re.search(r"(20\d{6})", req.question or "")
        if m:
            req.date = m.group(1)

    if "auc" in q_lower or "performance" in q_lower:
        auc = model.get("auc_score")
        if auc is not None:
            answer_parts.append(f"AUC: {auc:.3f}")
    if "features" in q_lower or "important" in q_lower:
        tf = model.get("top_features") or []
        if tf:
            top = ", ".join([f"{x.get('feature')} ({x.get('importance'):.3f})" for x in tf[:5]])
            answer_parts.append(f"Top features: {top}")
    # Date-specific stats
    if ("date" in q_lower or req.date or "what was the mean nir" in q_lower or "high vegetation" in q_lower) and ts.get("date"):
        # If a date is provided, report its mean_nir if available
        if req.date and req.date in ts.get("date", []):
            idx = ts["date"].index(req.date)
            try:
                mn = ts.get("mean_nir", [None])[idx]
                hv = ts.get("high_veg_percent", [None])[idx]
                if mn is not None:
                    answer_parts.append(f"On {req.date}: mean NIR {mn:.2f}")
                if hv is not None:
                    answer_parts.append(f"High vegetation {hv:.1f}%")
            except Exception:
                pass
    # Date range
    if "date range" in q_lower or "range covered" in q_lower:
        dates = ts.get("date") or []
        if dates:
            answer_parts.append(f"Date range: {min(dates)} to {max(dates)}")
    # Significant changes summary
    if "significant changes" in q_lower or "blooming" in q_lower or "changes" in q_lower or (req.mode and req.mode.lower() in ["scientist", "common", "farmer"]):
        changes = blooming.get("changes") or []
        significant = [c for c in changes if c.get("is_significant")]
        sig_count = len(significant)
        if sig_count:
            answer_parts.append(f"Significant changes: {sig_count}")
            # Try to include place names from GeoJSON coordinates
            try:
                gj = _load_json(CHANGES_GEOJSON_PATH) or {}
                features = gj.get("features", []) if isinstance(gj, dict) else []
                # Map date_to -> (lat,lon)
                date_to_latlon: Dict[str, Any] = {}
                for f in features:
                    props = f.get("properties", {})
                    if props.get("is_significant"):
                        dt = props.get("date_to")
                        coords = f.get("geometry", {}).get("coordinates", [])
                        if isinstance(coords, list) and len(coords) == 2:
                            date_to_latlon[dt] = (float(coords[1]), float(coords[0]))
                locs: List[str] = []
                for c in significant[:5]:
                    dt = c.get("date_to")
                    latlon = date_to_latlon.get(dt)
                    place = None
                    if latlon and requests is not None:
                        # reverse geocode
                        try:
                            url = "https://nominatim.openstreetmap.org/reverse"
                            params = {"format": "jsonv2", "lat": f"{latlon[0]}", "lon": f"{latlon[1]}", "zoom": "10", "addressdetails": 1}
                            headers = {"User-Agent": "BloomingDetection/1.0"}
                            resp = requests.get(url, params=params, headers=headers, timeout=10)
                            if resp.ok:
                                data = resp.json()
                                addr = data.get("address", {})
                                parts = [addr.get("city") or addr.get("town") or addr.get("village"), addr.get("state") or addr.get("region"), addr.get("country")]
                                place = ", ".join([p for p in parts if p]) or data.get("display_name")
                                time.sleep(1)
                        except Exception:
                            place = None
                    if place:
                        locs.append(f"{dt} near {place}")
                    elif latlon:
                        locs.append(f"{dt} at ({latlon[0]:.4f}, {latlon[1]:.4f})")
                    else:
                        locs.append(f"{dt}")
                if locs:
                    answer_parts.append("Where: " + ", ".join(locs))
            except Exception:
                pass
        elif changes:
            answer_parts.append("No significant changes flagged.")

    # Phenology date range (all modes may ask)
    if ("date range" in q_lower or "phenology" in q_lower) or (req.mode and req.mode.lower() in ["scientist", "common"]):
        dates = ts.get("date") or []
        if dates:
            answer_parts.append(f"Date range: {min(dates)} to {max(dates)}")

    # Next bloom prediction (heuristic)
    if "next bloom" in q_lower or (req.mode and req.mode.lower() in ["scientist", "farmer", "common"]):
        import datetime as _dt
        # use intervals between significant changes as cycle length
        sig_dates = [c.get("date_to") for c in (blooming.get("changes") or []) if c.get("is_significant")]
        try:
            sig_dates_dt = sorted([_dt.datetime.strptime(d, "%Y%m%d") for d in sig_dates])
            if len(sig_dates_dt) >= 2:
                deltas = [(sig_dates_dt[i]-sig_dates_dt[i-1]).days for i in range(1, len(sig_dates_dt))]
                if deltas:
                    deltas_sorted = sorted(deltas)
                    median_days = deltas_sorted[len(deltas_sorted)//2]
                    pred = sig_dates_dt[-1] + _dt.timedelta(days=median_days)
                    answer_parts.append(f"Next bloom (heuristic): ~{pred.strftime('%Y%m%d')} (+/- {median_days//2} days)")
        except Exception:
            pass

    # Blooming area percent vs historical
    if "area" in q_lower or "%" in q_lower or (req.mode and req.mode.lower() in ["scientist", "common"]):
        dates = ts.get("date") or []
        hv = ts.get("high_veg_percent") or []
        if dates and hv:
            try:
                hist_mean = sum(hv)/len(hv)
                current = hv[-1]
                change_pct = ((current - hist_mean) / hist_mean) * 100.0 if hist_mean else 0.0
                answer_parts.append(f"Blooming area vs historical: {change_pct:.1f}% (current {current:.1f}%, hist {hist_mean:.1f}%)")
            except Exception:
                pass

    # Farmer risk flags (heuristic)
    if "pest" in q_lower or "drought" in q_lower or "damage" in q_lower or (req.mode and req.mode.lower() == "farmer"):
        mn = ts.get("mean_nir") or []
        lv = ts.get("low_veg_percent") or []
        risk_msgs: List[str] = []
        try:
            if len(mn) >= 2 and (mn[-2] - mn[-1]) > 8:  # sharp drop
                risk_msgs.append("Possible stress: sharp NIR drop")
            if len(lv) >= 2 and (lv[-1] - lv[-2]) > 3:
                risk_msgs.append("Rising low-vegetation area")
        except Exception:
            pass
        if risk_msgs:
            answer_parts.append("Farmer alerts: " + ", ".join(risk_msgs))
    # Outputs available
    if "outputs" in q_lower or "saved" in q_lower or "plots" in q_lower or "csv" in q_lower:
        outputs: List[str] = []
        # Common artifacts
        for f in ["blooming_time_series.png", "blooming_time_series.csv", "blooming_changes.csv"]:
            full = os.path.join(PROCESSED_DIR, f)
            if os.path.exists(full):
                outputs.append(f"/static/{f}")
        # ML artifacts
        for f in ["model_metadata.json", "feature_importance.csv", "xgboost_model_results.png"]:
            full = os.path.join(PROCESSED_DIR, "ml_models", f)
            if os.path.exists(full):
                outputs.append(f"/static/ml_models/{f}")
        if outputs:
            answer_parts.append("Outputs: " + ", ".join(outputs))
            answer_parts.append(f"Saved under: {PROCESSED_DIR}")

    # Pollen Q&A enrichment
    if 'pollen' in q_lower and pollen.get('date'):
        # risk at a specific date
        if req.date and req.date in pollen['date']:
            i = pollen['date'].index(req.date)
            try:
                r = pollen['pollen_risk'][i]
                if r == r:
                    answer_parts.append(f"Pollen risk on {req.date}: {r:.2f}")
            except Exception:
                pass
        # correlation with vegetation
        if 'correl' in q_lower or 'correlation' in q_lower:
            try:
                import math
                x = pollen['pollen_risk']
                y = pollen['high_veg_percent']
                n = min(len(x), len(y))
                if n >= 3:
                    xs = x[:n]; ys = y[:n]
                    mx = sum(xs)/n; my = sum(ys)/n
                    num = sum((xs[j]-mx)*(ys[j]-my) for j in range(n))
                    den = math.sqrt(sum((xs[j]-mx)**2 for j in range(n)) * sum((ys[j]-my)**2 for j in range(n)))
                    if den > 0:
                        answer_parts.append(f"Correlation (risk vs high veg): {num/den:.2f}")
            except Exception:
                pass
        # trend across the range
        if 'trend' in q_lower:
            r = pollen.get('pollen_risk', [])
            if len(r) >= 2:
                first = sum(r[:len(r)//2]) / max(1, len(r)//2)
                second = sum(r[len(r)//2:]) / max(1, len(r)-len(r)//2)
                trend = 'increasing' if second > first else 'decreasing' if second < first else 'flat'
                answer_parts.append(f"Risk trend: {trend}")
        # farmer weekly level and stress
        if req.mode and req.mode.lower() == 'farmer':
            r = pollen.get('pollen_risk', [])
            if r:
                latest = r[-7:] if len(r) >= 7 else r
                avg = sum(latest) / len(latest)
                level = 'high' if avg > 0.7 else 'medium' if avg > 0.4 else 'low'
                answer_parts.append(f"Weekly pollen risk: {level} ({avg:.2f})")
            rs = pollen.get('risk_stress', [])
            if len(rs) >= 2 and (rs[-1] - rs[-2]) > 0.1:
                answer_parts.append('Alert: vegetation stress rising with pollen risk')
        # common: above/below normal now
        r = pollen.get('pollen_risk', [])
        if len(r) >= 2:
            mean = sum(r[:-1]) / max(1, len(r)-1)
            cur = r[-1]
            cmp = 'above' if cur > mean else 'below' if cur < mean else 'at'
            answer_parts.append(f"Current pollen risk is {cmp} normal ({cur:.2f} vs {mean:.2f})")

    if not answer_parts and narratives:
        # Fallback to a general narrative if present
        general = narratives.get("summary")
        if isinstance(general, str):
            answer_parts.append(general)

    if not answer_parts:
        answer_parts.append("No specific info found. Try asking about AUC, features, or a date.")

    return {"answer": " | ".join(answer_parts)}


# To run: uvicorn server.app:app --reload --port 8000


#... (NaN KB restante(s))