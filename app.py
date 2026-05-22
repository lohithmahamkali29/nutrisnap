from __future__ import annotations

import datetime as dt
import base64
import json
import os
import random
import urllib.error
import urllib.request
from pathlib import Path

import streamlit as st


APP_DIR = Path(__file__).parent

st.set_page_config(
    page_title="NutriSnap",
    page_icon="NS",
    layout="centered",
    initial_sidebar_state="collapsed",
)

css_path = APP_DIR / "style.css"
if css_path.exists():
    st.markdown(f"<style>{css_path.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)


PRESET_FOODS = {
    "avocado": {
        "name": "Avocado Toast with Egg",
        "category": "Breakfast",
        "calories": 380,
        "protein": 14,
        "carbs": 28,
        "fat": 22,
        "ingredients": "Sourdough, avocado, egg, tomato, chili flakes",
        "icon": "AV",
    },
    "salmon": {
        "name": "Salmon Quinoa Salad",
        "category": "Lunch",
        "calories": 580,
        "protein": 42,
        "carbs": 35,
        "fat": 28,
        "ingredients": "Salmon, quinoa, spinach, cucumber, olive oil",
        "icon": "SA",
    },
    "burger": {
        "name": "Cheeseburger and Fries",
        "category": "Dinner",
        "calories": 920,
        "protein": 48,
        "carbs": 78,
        "fat": 46,
        "ingredients": "Bun, beef patty, cheddar, sauce, fries",
        "icon": "BG",
    },
    "oats": {
        "name": "Blueberry Banana Oatmeal",
        "category": "Breakfast",
        "calories": 340,
        "protein": 10,
        "carbs": 62,
        "fat": 6,
        "ingredients": "Oats, almond milk, blueberry, banana, chia",
        "icon": "OA",
    },
}


def load_env() -> None:
    env_path = APP_DIR / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        clean_line = line.strip()
        if not clean_line or clean_line.startswith("#") or "=" not in clean_line:
            continue
        key, value = clean_line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def init_state() -> None:
    defaults = {
        "daily_target": 2000,
        "burned": 320,
        "profile_age": 28,
        "profile_height": 170,
        "profile_weight": 72.0,
        "profile_sex": "Male",
        "profile_activity": "Moderately active",
        "profile_goal": "Lose weight",
        "suggested_target": 2000,
        "active_tab": "Home",
        "scan_mode": False,
        "scanned_item": None,
        "pending_photo": None,
        "pending_photo_mime": None,
        "analysis_error": None,
        "streak": 5,
        "meals": [
            {
                "id": 1,
                "name": "Greek Yogurt and Berries",
                "category": "Breakfast",
                "calories": 280,
                "protein": 22,
                "carbs": 18,
                "fat": 4,
                "time": "08:15 AM",
                "notes": "",
            },
            {
                "id": 2,
                "name": "Grilled Chicken Caesar Wrap",
                "category": "Lunch",
                "calories": 520,
                "protein": 38,
                "carbs": 42,
                "fat": 16,
                "time": "01:30 PM",
                "notes": "",
            },
        ],
    }
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)


load_env()


def calculate_daily_target(age: int, height_cm: int, weight_kg: float, sex: str, activity: str, goal: str) -> tuple[int, int]:
    """Estimate daily calories using Mifflin-St Jeor plus simple goal adjustment."""
    sex_offset = 5 if sex == "Male" else -161
    bmr = (10 * weight_kg) + (6.25 * height_cm) - (5 * age) + sex_offset
    activity_factor = {
        "Sedentary": 1.2,
        "Lightly active": 1.375,
        "Moderately active": 1.55,
        "Highly active": 1.725,
    }[activity]
    maintenance = int(round(bmr * activity_factor))
    goal_delta = {
        "Lose weight": -400,
        "Maintain weight": 0,
        "Build muscle": 300,
    }[goal]
    target = max(1200, min(3500, maintenance + goal_delta))
    return maintenance, int(round(target / 50) * 50)


def adjusted_scan_item(item: dict, portion: str, oil: str, cooking_method: str) -> dict:
    portion_factor = {
        "Small": 0.75,
        "Regular": 1.0,
        "Large": 1.25,
    }[portion]
    oil_calories = {
        "No added oil": 0,
        "1 tsp oil": 40,
        "1 tbsp oil": 120,
        "Heavy oil / fried": 220,
    }[oil]
    method_calories = {
        "Raw / fresh": 0,
        "Boiled / steamed": 0,
        "Grilled / roasted": 35,
        "Pan fried": 90,
        "Deep fried": 180,
    }[cooking_method]
    adjusted = item.copy()
    adjusted["calories"] = int(round((item["calories"] * portion_factor) + oil_calories + method_calories))
    adjusted["protein"] = int(round(item["protein"] * portion_factor))
    adjusted["carbs"] = int(round(item["carbs"] * portion_factor))
    adjusted["fat"] = int(round((item["fat"] * portion_factor) + (oil_calories / 9) + (method_calories / 18)))
    adjusted["scan_notes"] = f"{portion} portion, {oil}, {cooking_method}"
    return adjusted


def fallback_ai_estimate() -> dict:
    item = random.choice(list(PRESET_FOODS.values()))
    return {
        "name": item["name"],
        "category": item["category"],
        "calories": item["calories"],
        "protein": item["protein"],
        "carbs": item["carbs"],
        "fat": item["fat"],
        "ingredients": item["ingredients"],
        "confidence": 0.55,
        "icon": "AI",
        "source": "fallback estimate",
    }


def parse_json_object(text: str) -> dict:
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("AI response did not contain JSON.")
    return json.loads(text[start : end + 1])


def analyze_photo_with_openrouter(image_bytes: bytes, mime_type: str) -> dict:
    api_key = os.getenv("OPENROUTER_API_KEY")
    if not api_key:
        raise RuntimeError("OPENROUTER_API_KEY is missing in .env.")

    image_b64 = base64.b64encode(image_bytes).decode("ascii")
    model = os.getenv("OPENROUTER_MODEL", "google/gemini-2.5-flash")
    target = st.session_state.suggested_target or st.session_state.daily_target
    prompt = (
        "You are a nutrition estimation assistant. Analyze this meal photo and estimate nutrition. "
        "Return only valid JSON with these keys: name, category, calories, protein, carbs, fat, "
        "ingredients, confidence. Use integers for calories/protein/carbs/fat. "
        f"The user's suggested daily calorie target is {target} kcal. Do not include medical advice."
    )
    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime_type};base64,{image_b64}"},
                    },
                ],
            }
        ],
        "temperature": 0.2,
        "max_tokens": 500,
    }
    request = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "http://localhost:8501",
            "X-Title": "NutriSnap",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"OpenRouter request failed: {exc.code} {details[:240]}") from exc

    text = data["choices"][0]["message"]["content"]
    estimate = parse_json_object(text)
    return {
        "name": str(estimate.get("name", "Scanned Meal")),
        "category": str(estimate.get("category", "Meal")),
        "calories": int(estimate.get("calories", 500)),
        "protein": int(estimate.get("protein", 20)),
        "carbs": int(estimate.get("carbs", 50)),
        "fat": int(estimate.get("fat", 18)),
        "ingredients": ", ".join(estimate.get("ingredients", []))
        if isinstance(estimate.get("ingredients"), list)
        else str(estimate.get("ingredients", "Estimated from photo")),
        "confidence": float(estimate.get("confidence", 0.7)),
        "icon": "AI",
        "source": f"OpenRouter {model}",
    }


def target_verdict(calories: int) -> tuple[str, str]:
    target = st.session_state.suggested_target or st.session_state.daily_target
    meal_share = calories / max(1, target)
    if meal_share <= 0.25:
        return "Nice fit", f"This is about {int(meal_share * 100)}% of your suggested daily target."
    if meal_share <= 0.40:
        return "Okay meal", f"This is about {int(meal_share * 100)}% of your target, so keep the rest of the day lighter."
    return "Heavy for your target", f"This is about {int(meal_share * 100)}% of your target, so it may make deficit harder today."


def totals() -> tuple[int, int, int, int, int, int, bool]:
    consumed = sum(meal["calories"] for meal in st.session_state.meals)
    protein = sum(meal["protein"] for meal in st.session_state.meals)
    carbs = sum(meal["carbs"] for meal in st.session_state.meals)
    fat = sum(meal["fat"] for meal in st.session_state.meals)
    net = consumed - st.session_state.burned
    balance = st.session_state.daily_target - net
    is_deficit = net <= st.session_state.daily_target
    return consumed, protein, carbs, fat, net, balance, is_deficit


def metric_pill(label: str, value: str, color: str) -> None:
    st.markdown(
        f"""
        <div class="metric-pill">
            <span style="color:{color};">{value}</span>
            <small>{label}</small>
        </div>
        """,
        unsafe_allow_html=True,
    )


def add_meal(item: dict) -> None:
    st.session_state.meals.append(
        {
            "id": int(dt.datetime.now().timestamp()),
            "name": item["name"],
            "category": item["category"],
            "calories": item["calories"],
            "protein": item["protein"],
            "carbs": item["carbs"],
            "fat": item["fat"],
            "time": dt.datetime.now().strftime("%I:%M %p"),
            "notes": item.get("scan_notes", ""),
        }
    )
    st.session_state.scanned_item = None
    st.session_state.pending_photo = None
    st.session_state.pending_photo_mime = None
    st.session_state.analysis_error = None
    st.session_state.scan_mode = False
    st.toast(f"Logged {item['name']} ({item['calories']} kcal)")
    st.rerun()


def render_scanner() -> None:
    left, center = st.columns([1, 5])
    with left:
        if st.button("Back", key="scanner_back"):
            st.session_state.scan_mode = False
            st.session_state.scanned_item = None
            st.session_state.pending_photo = None
            st.session_state.pending_photo_mime = None
            st.session_state.analysis_error = None
            st.rerun()
    with center:
        st.markdown("<h2 class='screen-title'>Meal Scanner</h2>", unsafe_allow_html=True)

    st.markdown(
        """
        <div class="scanner-laser-container scanner-frame">
            <div class="scanner-laser"></div>
            <div class="scanner-corners">
                <div class="scanner-corner corner-tl"></div>
                <div class="scanner-corner corner-tr"></div>
                <div class="scanner-corner corner-bl"></div>
                <div class="scanner-corner corner-br"></div>
            </div>
            <div class="scanner-placeholder">
                <div>Camera</div>
                <p>Camera preview opens below</p>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.caption("Live camera needs HTTPS on many mobile browsers. If it does not open, use the photo picker below.")
    camera_image = st.camera_input("Capture meal photo", key="meal_camera")
    uploaded_image = st.file_uploader(
        "Take or upload meal photo",
        type=["jpg", "jpeg", "png"],
        key="meal_photo_upload",
        help="On mobile, this usually opens Camera, Gallery, or Files.",
    )
    photo_file = camera_image or uploaded_image
    if photo_file:
        st.session_state.pending_photo = photo_file.getvalue()
        st.session_state.pending_photo_mime = getattr(photo_file, "type", None) or "image/jpeg"
        st.success("Photo ready. Tap Analyze meal to estimate calories.")

    if st.session_state.pending_photo and st.session_state.scanned_item is None:
        if st.button("Analyze meal", key="analyze_meal_btn", type="primary"):
            st.session_state.analysis_error = None
            with st.spinner("Analyzing meal and comparing with your calorie target..."):
                try:
                    st.session_state.scanned_item = analyze_photo_with_openrouter(
                        st.session_state.pending_photo,
                        st.session_state.pending_photo_mime,
                    )
                except Exception as exc:
                    st.session_state.analysis_error = str(exc)
                    st.session_state.scanned_item = fallback_ai_estimate()
            st.rerun()

    if st.session_state.analysis_error:
        st.warning(
            "AI API call failed, so a demo estimate was used. "
            f"Reason: {st.session_state.analysis_error}"
        )

    st.markdown("<h3 class='section-title'>Quick scanner demo</h3>", unsafe_allow_html=True)
    cols = st.columns(2)
    for index, (key, item) in enumerate(PRESET_FOODS.items()):
        with cols[index % 2]:
            if st.button(f"{item['icon']} {item['name']}", key=f"preset_{key}"):
                st.session_state.scanned_item = item
                st.rerun()

    if st.session_state.scanned_item:
        item = st.session_state.scanned_item
        st.markdown(
            f"""
            <div class="premium-card scan-result">
                <div class="scan-icon">{item["icon"]}</div>
                <div>
                    <h3>{item["name"]}</h3>
                    <p>{item["ingredients"]}</p>
                    <p>Source: {item.get("source", "demo preset")} - confidence {int(float(item.get("confidence", 0.8)) * 100)}%</p>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        st.markdown("<h3 class='section-title'>Optional meal details</h3>", unsafe_allow_html=True)
        portion = st.selectbox("Portion size", ["Regular", "Small", "Large"], key="scan_portion")
        oil = st.selectbox("Oil used", ["No added oil", "1 tsp oil", "1 tbsp oil", "Heavy oil / fried"], key="scan_oil")
        cooking_method = st.selectbox(
            "Cooking method",
            ["Raw / fresh", "Boiled / steamed", "Grilled / roasted", "Pan fried", "Deep fried"],
            key="scan_method",
        )
        adjusted_item = adjusted_scan_item(item, portion, oil, cooking_method)
        verdict_title, verdict_text = target_verdict(adjusted_item["calories"])

        c1, c2, c3, c4 = st.columns(4)
        with c1:
            metric_pill("KCAL", str(adjusted_item["calories"]), "#8b5cf6")
        with c2:
            metric_pill("Protein", f"{adjusted_item['protein']}g", "#f43f5e")
        with c3:
            metric_pill("Carbs", f"{adjusted_item['carbs']}g", "#3b82f6")
        with c4:
            metric_pill("Fat", f"{adjusted_item['fat']}g", "#eab308")

        st.info(f"Adjusted from scan details: {adjusted_item['scan_notes']}.")
        st.success(f"{verdict_title}: {verdict_text}")

        discard, save = st.columns(2)
        with discard:
            if st.button("Discard", key="discard_scan"):
                st.session_state.scanned_item = None
                st.session_state.pending_photo = None
                st.session_state.pending_photo_mime = None
                st.session_state.analysis_error = None
                st.rerun()
        with save:
            if st.button("Add to log", key="save_scan", type="primary"):
                add_meal(adjusted_item)


def render_profile_calculator() -> None:
    st.markdown("<h3 class='section-title'>Profile calorie suggestion</h3>", unsafe_allow_html=True)
    st.caption("This is a formula-based estimate for now. Later, AI can personalize it with food history and health context.")
    p1, p2 = st.columns(2)
    with p1:
        st.session_state.profile_age = st.number_input("Age", 13, 90, st.session_state.profile_age, 1)
        st.session_state.profile_height = st.number_input("Height (cm)", 120, 230, st.session_state.profile_height, 1)
        st.session_state.profile_weight = st.number_input("Weight (kg)", 30.0, 220.0, st.session_state.profile_weight, 0.5)
    with p2:
        st.session_state.profile_sex = st.selectbox(
            "Sex",
            ["Male", "Female"],
            index=["Male", "Female"].index(st.session_state.profile_sex),
        )
        st.session_state.profile_activity = st.selectbox(
            "Activity",
            ["Sedentary", "Lightly active", "Moderately active", "Highly active"],
            index=["Sedentary", "Lightly active", "Moderately active", "Highly active"].index(
                st.session_state.profile_activity
            ),
        )
        st.session_state.profile_goal = st.selectbox(
            "Goal",
            ["Lose weight", "Maintain weight", "Build muscle"],
            index=["Lose weight", "Maintain weight", "Build muscle"].index(st.session_state.profile_goal),
        )

    maintenance, suggested = calculate_daily_target(
        st.session_state.profile_age,
        st.session_state.profile_height,
        st.session_state.profile_weight,
        st.session_state.profile_sex,
        st.session_state.profile_activity,
        st.session_state.profile_goal,
    )
    st.session_state.suggested_target = suggested
    st.success(f"Estimated maintenance: {maintenance} kcal/day. Suggested target: {suggested} kcal/day.")
    if st.button("Use suggested target", key="use_suggested_target", type="primary"):
        st.session_state.daily_target = suggested
        st.rerun()


def render_home() -> None:
    consumed, protein, carbs, fat, net, balance, is_deficit = totals()
    progress = min(100, max(0, int((net / st.session_state.daily_target) * 100)))
    dash_offset = int(440 * (1 - progress / 100))
    status_class = "status-deficit" if is_deficit else "status-surplus"
    status_text = (
        f"Calorie Deficit: {balance} kcal remaining"
        if is_deficit
        else f"Calorie Surplus: {abs(balance)} kcal over target"
    )
    net_explanation = (
        f"You have burned {abs(net)} kcal more than you have eaten so far."
        if net < 0
        else "Net calories means food eaten minus exercise calories burned."
    )

    st.markdown(
        f"""
        <div class="app-header">
            <div>
                <span>TODAY, {dt.datetime.now().strftime("%B %d")}</span>
                <h1>Hi, Alex</h1>
            </div>
            <div class="streak">{st.session_state.streak}d streak</div>
        </div>
        <div class="status-banner {status_class}">
            <strong>{status_text}</strong>
            <small>Net calories count food minus exercise.</small>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.markdown("<div class='premium-card'>", unsafe_allow_html=True)
    st.markdown(
        f"""
        <div class="calorie-circle-container">
            <svg class="calorie-circle-svg" viewBox="0 0 160 160">
                <defs>
                    <linearGradient id="ring-gradient" x1="0%" y1="0%" x2="100%" y2="100%">
                        <stop offset="0%" stop-color="#10b981" />
                        <stop offset="100%" stop-color="#6366f1" />
                    </linearGradient>
                </defs>
                <circle class="calorie-circle-bg" cx="80" cy="80" r="70" />
                <circle class="calorie-circle-progress" cx="80" cy="80" r="70"
                    stroke-dasharray="440" stroke-dashoffset="{dash_offset}" />
            </svg>
            <div class="calorie-circle-text">
                <span class="calorie-circle-val">{net}</span>
                <span class="calorie-circle-lbl">Net kcal</span>
                <small>{progress}% of {st.session_state.daily_target}</small>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    c1, c2, c3 = st.columns(3)
    with c1:
        metric_pill("Consumed", str(consumed), "#f3f4f6")
    with c2:
        metric_pill("Burned", str(st.session_state.burned), "#10b981")
    with c3:
        metric_pill("Balance", str(balance), "#f59e0b")
    st.caption(net_explanation)
    st.markdown("</div>", unsafe_allow_html=True)

    st.markdown("<div class='scan-btn-container'>", unsafe_allow_html=True)
    if st.button("Scan Meal", key="scan_meal", type="primary"):
        st.session_state.scan_mode = True
        st.rerun()
    st.markdown("</div>", unsafe_allow_html=True)

    st.markdown("<h3 class='section-title'>Macros</h3>", unsafe_allow_html=True)
    target_protein = int((st.session_state.daily_target * 0.30) / 4)
    target_carbs = int((st.session_state.daily_target * 0.45) / 4)
    target_fat = int((st.session_state.daily_target * 0.25) / 9)
    st.progress(min(1.0, protein / max(1, target_protein)), text=f"Protein {protein}g / {target_protein}g")
    st.progress(min(1.0, carbs / max(1, target_carbs)), text=f"Carbs {carbs}g / {target_carbs}g")
    st.progress(min(1.0, fat / max(1, target_fat)), text=f"Fat {fat}g / {target_fat}g")

    st.markdown("<h3 class='section-title'>Meals logged</h3>", unsafe_allow_html=True)
    for index, meal in enumerate(st.session_state.meals):
        row, action = st.columns([5, 1])
        with row:
            notes_html = f"<small>{meal.get('notes', '')}</small>" if meal.get("notes") else ""
            st.markdown(
                f"""
                <div class="meal-row">
                    <div>
                        <small>{meal["category"]} - {meal["time"]}</small>
                        <strong>{meal["name"]}</strong>
                        <span>{meal["calories"]} kcal - P {meal["protein"]}g - C {meal["carbs"]}g - F {meal["fat"]}g</span>
                        {notes_html}
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )
        with action:
            if st.button("X", key=f"delete_{meal['id']}_{index}"):
                st.session_state.meals.pop(index)
                st.rerun()

    render_profile_calculator()

    st.markdown("<h3 class='section-title'>Demo controls</h3>", unsafe_allow_html=True)
    st.session_state.daily_target = st.slider("Daily calorie target", 1200, 3500, st.session_state.daily_target, 100)
    st.session_state.burned = st.slider("Exercise calories burned", 0, 1200, st.session_state.burned, 20)


def render_history() -> None:
    st.markdown("<h2 class='screen-title'>History</h2>", unsafe_allow_html=True)
    for day, calories, status in [
        ("Yesterday", 1820, "Deficit"),
        ("Saturday", 1540, "Deficit"),
        ("Friday", 2200, "Surplus"),
    ]:
        st.markdown(
            f"<div class='meal-row'><strong>{day}</strong><span>{calories} kcal - {status}</span></div>",
            unsafe_allow_html=True,
        )


def render_settings() -> None:
    st.markdown("<h2 class='screen-title'>Settings</h2>", unsafe_allow_html=True)
    st.write("Profile values can be edited on the Home screen to calculate the suggested daily calorie target.")
    st.selectbox("Fitness objective", ["Lose weight", "Maintain weight", "Build muscle"])
    st.selectbox("Activity level", ["Sedentary", "Lightly active", "Moderately active", "Highly active"], index=2)
    st.toggle("Push notifications", value=True)
    st.toggle("Camera auto flash", value=False)


def render_nav() -> None:
    st.markdown("<div class='nav-spacer'></div>", unsafe_allow_html=True)
    cols = st.columns(3)
    tabs = [("Home", "Home"), ("History", "History"), ("Settings", "Settings")]
    for col, (label, tab) in zip(cols, tabs):
        with col:
            if st.button(label, key=f"nav_{tab}", type="primary" if st.session_state.active_tab == tab else "secondary"):
                st.session_state.active_tab = tab
                st.session_state.scan_mode = False
                st.session_state.scanned_item = None
                st.rerun()


init_state()
if st.session_state.scan_mode:
    render_scanner()
elif st.session_state.active_tab == "History":
    render_history()
elif st.session_state.active_tab == "Settings":
    render_settings()
else:
    render_home()
render_nav()
