# time_utils.py - TIME FIX - Streamlit Cloud ka Time UTC hota hai, usme +5:30 add karna hai
# Pehle saara Time galat aa raha tha - 5:30 ghante peeche
# Ab har jagah IST hi aayega

from datetime import datetime, timedelta
import pytz

def ist_now():
    # Streamlit Cloud UTC me chalta hai, isliye +5:30 add karke IST banao
    try:
        ist = pytz.timezone("Asia/Kolkata")
        return datetime.now(ist)
    except Exception:
        return datetime.utcnow() + timedelta(hours=5, minutes=30)

def ist_now_str(fmt="%Y-%m-%d %H:%M:%S"):
    return ist_now().strftime(fmt)

def ist_date_str():
    return ist_now().strftime("%Y-%m-%d")

def ist_time_str():
    return ist_now().strftime("%H:%M:%S")
