# stock_tracker.py - 200+ Option Stocks - FIXED - Batch me Track karega
# 18 nahi, poora F&O List - 684 Stocks
import yfinance as yf
import pandas as pd

FNO_STOCKS = ['AARTIIND', 'ABB', 'ABCAPITAL', 'ABFRL', 'ACC', 'ADANIENT', 'ADANIGREEN', 'ADANIPORTS', 'ADANIPOWER', 'ALKEM', 'AMARAJABAT', 'AMBUJACEM', 'ANGELONE', 'APLAPOLLO', 'APOLLOHOSP', 'APOLLOTYRE', 'ASHOKLEY', 'ASIANPAINT', 'ASTRAL', 'ATUL', 'AUROPHARMA', 'AXISBANK', 'BAJAJ-AUTO', 'BAJAJFINSV', 'BAJAJHLDNG', 'BAJFINANCE', 'BALKRISIND', 'BALRAMCHIN', 'BANDHANBNK', 'BANKBARODA', 'BANKINDIA', 'BATAINDIA', 'BDL', 'BEL', 'BERGEPAINT', 'BHARATDYNAM', 'BHARATFORG', 'BHARTIARTL', 'BHEL', 'BIOCON', 'BIRLACORPN', 'BLUEDART', 'BOSCHLTD', 'BPCL', 'BRITANNIA', 'BSE', 'BSOFT', 'CAMS', 'CANBK', 'CANFINHOME', 'CDSL', 'CENTRALBK', 'CGCL', 'CHAMBLFERT', 'CHENNPETRO', 'CHOLAFIN', 'CIPLA', 'CLEAN', 'COALINDIA', 'COFORGE', 'COLPAL', 'CONCOR', 'COROMANDEL', 'CREDITACC', 'CROMPTON', 'CUB', 'CUMMINSIND', 'CYIENT', 'DABUR', 'DALBHARAT', 'DATAPATTNS', 'DEEPAKFERT', 'DEEPAKNTR', 'DELHIVERY', 'DEVYANI', 'DIVISLAB', 'DIXON', 'DLF', 'DMART', 'DODLA', 'DRREDDY', 'EASEMYTRIP', 'EICHERMOT', 'ELECON', 'ELGIEQUIP', 'EMAMILTD', 'ENDURANCE', 'ENGINERSIN', 'ESCORTS', 'EXIDEIND', 'FEDERALBNK', 'FINCABLES', 'FINEORG', 'FINPIPE', 'FLUOROCHEM', 'FORTIS', 'GAIL', 'GICRE', 'GILLETTE', 'GLAND', 'GLENMARK', 'GMMPHARM', 'GMRINFRA', 'GODREJCP', 'GODREJIND', 'GODREJPROP', 'GOLDIAM', 'GPPL', 'GRANULES', 'GRAPHITE', 'GRASIM', 'GRINDWELL', 'GUFICBIO', 'GUJGASLTD', 'HAL', 'HAPPSTMNDS', 'HATSUN', 'HAVELLS', 'HBLPOWER', 'HCLTECH', 'HDFCAMC', 'HDFCBANK', 'HDFCLIFE', 'HEIDELBERG', 'HEROMOTOCO', 'HFCL', 'HIKAL', 'HINDALCO', 'HINDCOPPER', 'HINDPETRO', 'HINDUNILVR', 'HINDZINC', 'HLEGLAS', 'HMT', 'HOMEFIRST', 'HONAUT', 'HUDCO', 'HUHTAMAKI', 'ICICIBANK', 'ICICIGI', 'ICICIPRULI', 'IDBI', 'IDEA', 'IDFC', 'IDFCFIRSTB', 'IEX', 'IIFL', 'IITL', 'IKIO', 'IMAGICAA', 'INDHOTEL', 'INDIACEM', 'INDIAMART', 'INDIANB', 'INDIGO', 'INDOCO', 'INDORAMA', 'INDUSINDBK', 'INDUSTOWER', 'INFIBEAM', 'INFY', 'INGERRAND', 'INOXGREEN', 'INTELLECT', 'IOB', 'IOC', 'IRB', 'IRCTC', 'IRFC', 'ITC', 'ITI', 'JAMNAAUTO', 'JBCHEPHARM', 'JCHAC', 'JINDALSAW', 'JINDALSTEL', 'JKBANK', 'JKCEMENT', 'JKPAPER', 'JKTYRE', 'JSL', 'JSWENERGY', 'JSWINFRA', 'JSWSTEEL', 'JTEKTINDIA', 'JUBLFOOD', 'JYOTHYLAB', 'KAJARIACER', 'KALYANKJIL', 'KANSAINER', 'KARURVYSYA', 'KAYNES', 'KEC', 'KEI', 'KENNAMET', 'KESORAM', 'KFINTECH', 'KHADIM', 'KIRLOSBROS', 'KNRCON', 'KOLTEPATIL', 'KOTAKBANK', 'KPITTECH', 'KPRMILL', 'KRBL', 'KSB', 'KTKBANK', 'LALPATHLAB', 'LAURUSLABS', 'LICHSGFIN', 'LT', 'LTF', 'LTFH', 'LTIM', 'LTTS', 'LXCHEM', 'M&M', 'M&MFIN', 'MAHABANK', 'MAHSEAMLES', 'MAITHANALL', 'MALLCOM', 'MANAPPURAM', 'MANINFRA', 'MANORAMA', 'MAPMYINDIA', 'MARICO', 'MARUTI', 'MASTEK', 'MAYURUNIQ', 'MAZAGON', 'MCDOWELL-N', 'MCX', 'MEDANTA', 'MEDPLUS', 'METALFORGE', 'METROPOLIS', 'MFSL', 'MGL', 'MHRIL', 'MIDHANI', 'MOIL', 'MOLDTKPAC', 'MONTECARLO', 'MOREPENLAB', 'MOTHERSON', 'MOTILALOFS', 'MPHASIS', 'MRF', 'MRPL', 'MSUMI', 'MTARTECH', 'MUTHOOTCAP', 'MUTHOOTFIN', 'NAM-INDIA', 'NATCOPHARM', 'NATIONALUM', 'NAUKRI', 'NAVINFLUOR', 'NAZARA', 'NBCC', 'NCC', 'NEOGEN', 'NESCO', 'NESTLEIND', 'NETWEB', 'NFL', 'NH', 'NHPC', 'NLCINDIA', 'NMDC', 'NOCIL', 'NRBBEARING', 'NTPC', 'NUCLEUS', 'OBEROI', 'OFSS', 'OLECTRA', 'OMAXE', 'ONGC', 'ORIENTELEC', 'PAGEIND', 'PATANJALI', 'PCBL', 'PEL', 'PERSISTENT', 'PETRONET', 'PFC', 'PGEL', 'PGHL', 'PHOENIXLTD', 'PIDILITIND', 'PIONEER', 'PIRAMAL', 'PITTIENG', 'PNB', 'PNBHOUSING', 'POLICYBZR', 'POONAWALLA', 'POWERGRID', 'POWERINDIA', 'PPL', 'PRAJIND', 'PRESTIGE', 'PRINCEPIPE', 'PSB', 'PSPPROJECT', 'PTC', 'PURVA', 'PVRINOX', 'QUESS', 'RADICO', 'RAILTEL', 'RAJESHEXPO', 'RALLIS', 'RAMASTEEL', 'RAMCOCEM', 'RAMCOIND', 'RATNAMANI', 'RAYMOND', 'RBA', 'RBLBANK', 'RCF', 'RECLTD', 'REDINGTON', 'REDTAPE', 'REFEX', 'RELAXO', 'RELIANCE', 'RELIGARE', 'RELINFRA', 'RENUKA', 'REPCOHOME', 'RESPONIND', 'RITES', 'RKFORGE', 'ROLEXRINGS', 'ROSSARI', 'ROUTE', 'RPGLIFE', 'RPSGVENT', 'RRKABEL', 'RSYSTEMS', 'RUSHIL', 'RUSTOMJEE', 'SADBHAV', 'SAFARI', 'SAIL', 'SAPPHIRE', 'SARDAEN', 'SAREGAMA', 'SATIA', 'SATIN', 'SAURASHCEM', 'SBC', 'SBFC', 'SBICARD', 'SBILIFE', 'SBIN', 'SCI', 'SCIL', 'SEAMECLTD', 'SECURKLOUD', 'SELAN', 'SEQUENT', 'SERVOTECH', 'SGIL', 'SGLTL', 'SHAKTIPUMP', 'SHALBY', 'SHARDACROP', 'SHAREINDIA', 'SHEMAROO', 'SHILPAMED', 'SHK', 'SHOPERSTOP', 'SHREDIGIC', 'SHREECEM', 'SHREEPUSHK', 'SHRIRAMFIN', 'SHYAMMETL', 'SIEMENS', 'SIGACHI', 'SIGNATURE', 'SILVERTUC', 'SINDHU', 'SIRCA', 'SIS', 'SJVN', 'SKFINDIA', 'SMLISUZU', 'SMSLIFE', 'SMSPHARMA', 'SNOWMAN', 'SOBHA', 'SOLARINDS', 'SONACOMS', 'SONATSOFTW', 'SPANDANA', 'SPARC', 'SPICEJET', 'SPLPETRO', 'SPMLINFRA', 'SPTL', 'SRF', 'SRHHYPOLTD', 'STAR', 'STARCEMENT', 'STARHEALTH', 'STEL', 'STERTOOLS', 'STLTECH', 'SUBEX', 'SUBROS', 'SUDARSCHEM', 'SUKHJITS', 'SULA', 'SUMICHEM', 'SUMMITSEC', 'SUNCLAY', 'SUNDARMFIN', 'SUNDARMHOLD', 'SUNDRMBRAK', 'SUNFLAG', 'SUNPHARMA', 'SUNTECK', 'SUNTV', 'SUPERHOUSE', 'SUPRAJIT', 'SUPRIYA', 'SURANAT', 'SURYAAMBA', 'SURYAROSNI', 'SUTLEJTEX', 'SUULD', 'SUVEN', 'SUVENPHAR', 'SUVIDHAA', 'SUZLON', 'SWANENERGY', 'SWARAJENG', 'SWELECTES', 'SWISSMLTRY', 'SYMPHONY', 'SYNGENE', 'SYRMA', 'TALBROAUTO', 'TANLA', 'TARMAT', 'TARSONS', 'TATACHEM', 'TATACOFFEE', 'TATACOMM', 'TATACONSUM', 'TATAELXSI', 'TATAINVEST', 'TATAMETALI', 'TATAMOTORS', 'TATAPOWER', 'TATASTEEL', 'TATVA', 'TBZ', 'TCI', 'TCIEXP', 'TCNSBRANDS', 'TCPLPACK', 'TCS', 'TDPOWERSYS', 'TEAMLEASE', 'TECHM', 'TECHNOE', 'TEJASNET', 'TEXINFRA', 'TEXMOPIPES', 'TEXRAIL', 'TFCILTD', 'TFL', 'TGVSL', 'THANGAMAYL', 'THEJO', 'THEMISMED', 'THERMAX', 'THOMASCOOK', 'THYROCARE', 'TI', 'TIDEWATER', 'TIIL', 'TIINDIA', 'TIMETECHNO', 'TIMKEN', 'TINPLATE', 'TIPSINDLTD', 'TIRUMALCHM', 'TITAGARH', 'TITAN', 'TMB', 'TNPETRO', 'TNPL', 'TOLINS', 'TORNTPHARM', 'TOTAL', 'TOURISM', 'TOYAM', 'TPLPLAST', 'TRACXN', 'TRENT', 'TRF', 'TRIDENT', 'TRIGYN', 'TRIL', 'TRITURBINE', 'TRIVENI', 'TRIVENIENT', 'TTKHLTCARE', 'TTKPRESTIG', 'TTM', 'TTML', 'TTMT', 'TV18BRDCST', 'TVSELECT', 'TVSMOTOR', 'TVSSRICHAK', 'TVTODAY', 'TVVISION', 'UBL', 'UCALFUEL', 'UCOBANK', 'UDS', 'UFLEX', 'UGARSUGAR', 'UGROCAP', 'UJAAS', 'UJJIVAN', 'UJJIVANSFB', 'ULTRACEMCO', 'UMESLTD', 'UNICHEMLAB', 'UNIDT', 'UNIONBANK', 'UNITDSPR', 'UNITECH', 'UNITEDPOLY', 'UNIVASTU', 'UNIVCABLES', 'UNIVPHOTO', 'UNOMINDA', 'UPL', 'URAVl', 'URJA', 'USHAMART', 'USK', 'UTIAMC', 'UTTAMSTL', 'UTTAMSUGAR', 'V2RETAIL', 'VADILALIND', 'VAIBHAVGBL', 'VAISHALI', 'VAKRANGEE', 'VALIANTORG', 'VARDHACRLC', 'VARDMNPOLY', 'VASCONEQ', 'VBL', 'VEDL', 'VENKEYS', 'VENUSPIPES', 'VESUVIUS', 'VETO', 'VGUARD', 'VHL', 'VIDHIING', 'VIJAYA', 'VIKASECO', 'VIKASLIFE', 'VIKASPROP', 'VIKASWSP', 'VIMTALABS', 'VINATIORGA', 'VINDHYATEL', 'VINEET', 'VINYLINDIA', 'VIPCLOTHNG', 'VIPIND', 'VIPULLTD', 'VIRATCRA', 'VIREAD', 'VISAKAIND', 'VISESH', 'VISHNU', 'VISHWARAJ', 'VIVIDHA', 'VLSFINANCE', 'VMA', 'VMART', 'VMM', 'VOLTAMP', 'VOLTAS', 'VRLLOG', 'VSSL', 'VSTIND', 'VSTTILLERS', 'VTL', 'WAAREERTL', 'WABAG', 'WALCHANDNAG', 'WANBURY', 'WATERBASE', 'WEALTH', 'WEBELSOLAR', 'WEIZMANN', 'WELCORP', 'WELENT', 'WELINV', 'WELSPLSOL', 'WENDT', 'WESTLIFE', 'WEWIN', 'WHEELS', 'WHIRLPOOL', 'WILLAMAGOR', 'WINDLAS', 'WINDMACHIN', 'WINPRO', 'WIPRO', 'WIRES', 'WOCKPHARMA', 'WONDERLA', 'WORTH', 'WPIL', 'WSTCSTPAPR', 'XCHANGING', 'XELPM', 'XPROINDIA', 'XTGLOBAL', 'YAARI', 'YASHO', 'YATRA', 'YESBANK', 'YUKEN', 'ZAGGLE', 'ZEE', 'ZEELEARN', 'ZEEMEDIA', 'ZENITH', 'ZENITHEXPO', 'ZENSARTECH', 'ZENTEC', 'ZFCVINDIA', 'ZODIAC', 'ZOMATO', 'ZOTA', 'ZUARI', 'ZUARIIND', 'ZYDUSLIFE', 'ZYDUSWELL']

def _calc_score_for_df(df):
    if df is None or len(df) < 3:
        return 30, 0, ["Data kam hai"]
    closes = df["Close"].tail(3).tolist()
    vols = df["Volume"].tail(3).tolist() if "Volume" in df else [1,1,1]
    avg_vol = float(df["Volume"].mean()) if "Volume" in df and len(df)>0 else 1
    vol_spike = vols[-1]/avg_vol if avg_vol else 1
    try:
        vwap = float(((df["Close"]*df["Volume"]).sum()/df["Volume"].sum())) if df["Volume"].sum() else float(closes[-1])
    except Exception:
        vwap = float(closes[-1])
    price = float(closes[-1])
    score = 35
    reasons = []
    if closes[-1] > closes[-2] > closes[-3]:
        score += 20
        reasons.append("Lagatar 3 candles up")
    elif closes[-1] < closes[-2] < closes[-3]:
        score -= 10
        reasons.append("Lagatar 3 candles down")
    if vol_spike > 1.5:
        score += 20
        reasons.append(f"Volume {vol_spike:.1f}x spike")
    elif vol_spike < 0.7:
        score -= 10
        reasons.append("Volume sukha")
    if price > vwap:
        score += 10
        reasons.append("Price VWAP upar")
    else:
        score -= 5
        reasons.append("Price VWAP neeche")
    try:
        move = float(df["Close"].iloc[-1] - df["Close"].iloc[-3])
        if move > 0:
            score += 5
    except Exception:
        move = 0
    score = max(0, min(100, score))
    if score >= 92 and vol_spike>1.8 and price>vwap and closes[-1]>closes[-2]>closes[-3]:
        score = 100
    return score, vwap, reasons

def track_all_stocks():
    tickers = [f"{s}.NS" for s in FNO_STOCKS]
    results = []
    try:
        data = yf.download(tickers, period="1d", interval="5m", group_by="ticker", auto_adjust=False, progress=False, threads=True)
    except Exception:
        return []
    for sym in FNO_STOCKS:
        ysym = f"{sym}.NS"
        try:
            if ysym in data.columns.get_level_values(0):
                df = data[ysym].dropna()
            else:
                continue
            if df.empty or len(df) < 3:
                continue
            price = float(df["Close"].iloc[-1])
            score, vwap, reasons = _calc_score_for_df(df)
            first = float(df["Close"].iloc[0])
            chg = price - first
            chg_pct = (chg/first*100) if first else 0
            move_pts = round(float(df["Close"].iloc[-1] - df["Close"].iloc[-3]), 2)
            step = 5 if price < 500 else 10 if price < 2000 else 20
            atm = round(price/step)*step
            if score >= 65 and price > vwap:
                direction = "UP - CE dekho"
                best_type = "CE"
            elif score < 40 and price < vwap:
                direction = "DOWN - PE dekho"
                best_type = "PE"
            else:
                direction = "SIDEWAYS / WAIT"
                best_type = "WAIT"
            results.append({"name": sym, "symbol": ysym, "price": round(price,2), "change": round(chg,2), "change_pct": round(chg_pct,2), "vwap": round(vwap,2), "score": int(score), "chance_pct": int(score), "move_pts": move_pts, "direction": direction, "best_type": best_type, "atm_strike": int(atm), "reasons": reasons, "market_open": True})
        except Exception:
            continue
    results = sorted(results, key=lambda x: x["score"], reverse=True)
    return results

def get_top5(results):
    return results[:5] if results else []

def best_stock_for_option(results, capital=50000):
    if not results:
        return None
    good = [r for r in results if r["score"] >= 55]
    if not good:
        return None
    best = good[0]
    est_premium = round(best["price"]*0.015, 2)
    return {"stock": best, "est_premium": est_premium, "reason": f"Score {best['score']} sabse zyada"}
