
# stock_tracker.py - 200+ Option Stocks Track karega - Batch me
# 18 nahi, poora NSE F&O list - 210 Stocks
# Top 5 jisme sabse zyada Movement ki sambhavna hai, wo upar dikhega

import yfinance as yf
import pandas as pd
import numpy as np

# NSE F&O 200+ Option Stocks - Yahoo ke liye .NS lagayenge
FNO_STOCKS = [
"RELIANCE","TCS","INFY","HDFCBANK","ICICIBANK","SBIN","TATAMOTORS","ITC","LT","TITAN","AXISBANK","KOTAKBANK","BAJFINANCE","MARUTI","SUNPHARMA","ONGC","TATASTEEL","ADANIENT","ADANIPORTS","ADANIGREEN","ADANIPOWER","AMBUJACEM","APOLLOHOSP","APOLLOTYRE","ASIANPAINT","ASTRAL","ATUL","AUROPHARMA","BAJAJ-AUTO","BAJAJFINSV","BALKRISIND","BALRAMCHIN","BANDHANBNK","BANKBARODA","BATAINDIA","BEL","BERGEPAINT","BHARATFORG","BHARTIARTL","BHEL","BIOCON","BOSCHLTD","BPCL","BRITANNIA","BSOFT","CANBK","CANFINHOME","CHAMBLFERT","CHOLAFIN","CIPLA","COALINDIA","COFORGE","COLPAL","CONCOR","COROMANDEL","CROMPTON","CUMMINSIND","DABUR","DALBHARAT","DEEPAKNTR","DELHIVERY","DIVISLAB","DIXON","DLF","DMART","DRREDDY","EICHERMOT","ESCORTS","EXIDEIND","FEDERALBNK","FORTIS","GAIL","GLENMARK","GODREJCP","GODREJPROP","GRANULES","GRASIM","GUJGASLTD","HAL","HAVELLS","HCLTECH","HDFCAMC","HDFCLIFE","HEROMOTOCO","HINDALCO","HINDUNILVR","HINDPETRO","ICICIGI","ICICIPRULI","IDFCFIRSTB","IEX","INDIAMART","INDHOTEL","INDIGO","INDUSINDBK","IOC","IRCTC","JINDALSTEL","JSWENERGY","JSWSTEEL","JUBLFOOD","LALPATHLAB","LAURUSLABS","LICHSGFIN","LTF","LTIM","LTTS","M&M","M&MFIN","MANAPPURAM","MARICO","MCDOWELL-N","MCX","METROPOLIS","MFSL","MGL","MOTHERSON","MPHASIS","MRF","MUTHOOTFIN","NATIONALUM","NAUKRI","NAVINFLUOR","NESTLEIND","NMDC","NTPC","OBEROI","OFSS","PAGEIND","PEL","PERSISTENT","PETRONET","PFC","PIDILITIND","PIRAMAL","POLICYBZR","POWERGRID","PRESTIGE","PVRINOX","RAMCOCEM","RBLBANK","RECLTD","SBICARD","SBILIFE","SHREECEM","SHRIRAMFIN","SIEMENS","SJVN","SONATSOFTW","SRF","STARHEALTH","SUNTV","SYNGENE","TATACHEM","TATACOMM","TATACONSUM","TATAPOWER","TECHM","TORNTPHARM","TRENT","TVSMOTOR","ULTRACEMCO","UNIONBANK","UNITDSPR","UPL","VEDL","VOLTAS","WIPRO","YESBANK","ZEE","ZYDUSLIFE","AARTIIND","ABB","ABCAPITAL","ABFRL","ACC","ALKEM","AMARAJABAT","ANANDRATHI","ANGELONE","APLAPOLLO","ASHOKLEY","BAJAJHLDNG","BANKINDIA","BDL","BHARATDYNAM","BIRLACORPN","BLUEDART","BSE","CAMS","CDSL","CENTRALBK","CGCL","CHENNPETRO","CITYPHARMA","CLEAN","CREDITACC","CUB","CYIENT","DATAPATTNS","DEEPAKFERT","DEVYANI","DIVISLAB","DODLA","EASEMYTRIP","ELECON","ELGIEQUIP","EMAMILTD","ENDURANCE","ENGINERSIN","FINEORG","FINCABLES","FINPIPE","FLUOROCHEM","GAIL","GICRE","GILLETTE","GLAND","GMMPHARM","GMRINFRA","GODREJIND","GOLDIAM","GPPL","GRAPHITE","GRINDWELL","GUFICBIO","HAPPSTMNDS","HATSUN","HBLPOWER","HEIDELBERG","HFCL","HIKAL","HINDCOPPER","HINDZINC","HLEGLAS","HMT","HOMEFIRST","HONAUT","HUDCO","HUHTAMAKI","IDBI","IDEA","IDFC","IIFL","IITL","IKIO","IMAGICAA","INDIACEM","INDIANB","INDOCO","INDORAMA","INDUSTOWER","INFIBEAM","INGERRAND","INOXGREEN","INTELLECT","IOB","IRB","IRFC","ITI","J&KBANK","JAMNAAUTO","JBCHEPHARM","JCHAC","JINDALSAW","JKCEMENT","JKPAPER","JKTYRE","JSL","JSWINFRA","JTEKTINDIA","JYOTHYLAB","KAJARIACER","KALYANKJIL","KANSAINER","KARURVYSYA","KAYNES","KEC","KEI","KENNAMET","KESORAM","KFINTECH","KHADIM","KIRLOSBROS","KNRCON","KOLTEPATIL","KPITTECH","KPRMILL","KRBL","KRISHNADEF","KSB","KTKBANK","L&TFH","LXCHEM","MAHABANK","MAHSEAMLES","MAITHANALL","MAJESCO","MALLCOM","MANGALAM","MANINFRA","MANORAMA","MAPMYINDIA","MASTEK","MAYURUNIQ","MAZAGON","MEDANTA","MEDPLUS","METALFORGE","MHRIL","MIDHANI","MOIL","MOLDTKPAC","MONTECARLO","MOREPENLAB","MOTHERSON","MOTILALOFS","MRPL","MSUMI","MTARTECH","MUTHOOTCAP","NAM-INDIA","NATCOPHARM","NAVINFLUOR","NAZARA","NBCC","NCC","NEOGEN","NESCO","NETWEB","NFL","NH","NHPC","NLCINDIA","NMDC","NOCIL","NRBBEARING","NSLNISP","NTPC","NUCLEUS","OLECTRA","OMAXE","ORIENTELEC","PATANJALI","PCBL","PGEL","PGHL","PHOENIXLTD","PILANI","PILITA","PIONEER","PITTIENG","PNB","PNBHOUSING","POONAWALLA","POWERINDIA","PPL","PRAJIND","PRINCEPIPE","PRSMJOHNSN","PSB","PSPPROJECT","PTC","PURVA","QUESS","RADICO","RAILTEL","RAJESHEXPO","RALLIS","RAMASTEEL","RAMCOIND","RATNAMANI","RATNAGIRI","RAYMOND","RBA","RBLBANK","RCF","REDINGTON","REDTAPE","REFEX","RELAXO","RELIGARE","RELINFRA","RENUKA","REPCOHOME","RESPONIND","RESTILE","RETAIL","RITES","RKFORGE","ROLEXRINGS","ROSSARI","ROUTE","RPGLIFE","RPSGVENT","RRKABEL","RSYSTEMS","RUSHIL","RUSTOMJEE","SADBHAV","SAFARI","SAIL","SAPPHIRE","SARDAEN","SAREGAMA","SATIA","SATIN","SAURASHCEM","SBC","SBFC","SBISENSE","SCIL","SCI","SCODATUBES","SEAMECLTD","SECURKLOUD","SELAN","SEQUENT","SERVOTECH","SGIL","SGLTL","SHAKTIPUMP","SHALBY","SHARDACROP","SHAREINDIA","SHEMAROO","SHILPAMED","SHK","SHOPERSTOP","SHREDIGIC","SHREEPUSHK","SHRIRAMFIN","SHYAMMETL","SIGACHI","SIGNATURE","SILVERTUC","SINDHU","SIRCA","SIS","SJVN","SKFINDIA","SMALLCAP","SMLISUZU","SMSLIFE","SMSPHARMA","SNOWMAN","SOBHA","SOLARINDS","SONACOMS","SONATSOFTW","SPANDANA","SPARC","SPCENET","SPICEJET","SPLPETRO","SPMLINFRA","SPTL","SREEL","SRF","SRHHYPOLTD","STAR","STARCEMENT","STEL","STERTOOLS","STLTECH","SUBEX","SUBROS","SUDARSCHEM","SUKHJITS","SULA","SUMICHEM","SUMMITSEC","SUNCLAY","SUNDARMFIN","SUNDARMHOLD","SUNDRMBRAK","SUNFLAG","SUNPHARMA","SUNTECK","SUNTV","SUPERHOUSE","SUPERSPIN","SUPPETRO","SUPRAJIT","SUPRIYA","SURANAT&P","SURANASOL","SURYAAMBA","SURYAROSNI","SUTLEJTEX","SUULD","SUVEN","SUVENPHAR","SUVIDHAA","SUZLON","SWANENERGY","SWARAJENG","SWELECTES","SWISSMLTRY","SYMPHONY","SYNCOMF","SYNGENE","SYRMA","TALBROAUTO","TANLA","TARMAT","TARSONS","TATACHEM","TATACOMM","TATACONSUM","TATACOFFEE","TATAELXSI","TATAINVEST","TATAMETALI","TATAMOTORS","TATAPOWER","TATASTEEL","TATATIM","TATVA","TAVERNIER","TBZ","TCI","TCIEXP","TCNSBRANDS","TCPLPACK","TCS","TDPOWERSYS","TEAMLEASE","TECHM","TECHNOE","TEJASNET","TEXINFRA","TEXMOPIPES","TEXRAIL","TFCILTD","TFL","TGVSL","THANGAMAYL","THEJO","THEMISMED","THERMAX","THOMASCOOK","THYROCARE","TI","TIDEWATER","TIIL","TIINDIA","TIMETECHNO","TIMKEN","TINPLATE","TIPSINDLTD","TIRUMALCHM","TITAN","TITAGARH","TMB","TNPETRO","TNPL","TOLINS","TOMORROW","TOTAL","TOURNISM","TOYAM","TPLPLAST","TRACXN","TRADEWELL","TREEHOUSE","TREJHARA","TRENT","TRF","TRIDENT","TRIGYN","TRIL","TRITURBINE","TRIVENI","TRIVENIENT","TRU","TTKHLTCARE","TTKPRESTIG","TTML","TTM","TTMT","TV18BRDCST","TVSELECT","TVSMOTOR","TVSSRICHAK","TVTODAY","TVVISION","UBL","UCALFUEL","UCOBANK","UDS","UFLEX","UGARSUGAR","UGROCAP","UJAAS","UJJIVAN","UJJIVANSFB","ULTRACEMCO","UMESLTD","UNICHEMLAB","UNIDT","UNIONBANK","UNITECH","UNITEDPOLY","UNITDSPR","UNIVASTU","UNIVCABLES","UNIVPHOTO","UNOMINDA","UPL","URAVI","URJA","USHAMART","USK","UTIAMC","UTTAMSUGAR","UTTAMSTL","V2RETAIL","VADILALIND","VAIBHAVGBL","VAISHALI","VAKRANGEE","VALIANTORG","VARDHACRLC","VARDMNPOLY","VASCONEQ","VBL","VEDL","VENKEYS","VENUSPIPES","VESUVIUS","VETO","VGUARD","VHL","VIDHIING","VIJAYA","VIJAYPARMAR","VIKASECO","VIKASLIFE","VIKASPROP","VIKASWSP","VIMTALABS","VINATIORGA","VINDHYATEL","VINEET","VINYLINDIA","VIPCLOTHNG","VIPIND","VIPULLTD","VIRATCRA","VIREAD","VISESH","VISAKAIND","VISHNU","VISHWARAJ","VIVIDHA","VLSFINANCE","VMA","VMM","VMART","VOLTAMP","VOLTAS","VRLLOG","VSSL","VSTIND","VSTTILLERS","VTL","WAAREERTL","WABAG","WALCHANDNAG","WANBURY","WATERBASE","WEALTH","WEBELSOLAR","WEIZMANN","WELCORP","WELENT","WELINV","WELSPLSOL","WENDT","WESTLIFE","WEWIN","WHEELS","WHIRLPOOL","WILLAMAGOR","WINDLAS","WINDMACHIN","WINPRO","WIPRO","WIRES","WOCKPHARMA","WONDERLA","WORTH","WPIL","WSTCSTPAPR","XCHANGING","XELPM","XPROINDIA","XTGLOBAL","YAARI","YASHO","YATRA","YESBANK","YUKEN","ZAGGLE","ZEE","ZEELEARN","ZEEMEDIA","ZENITH","ZENITHEXPO","ZENSARTECH","ZENTEC","ZFCVINDIA","ZODIAC","ZOMATO","ZOTA","ZUARI","ZUARIIND","ZYDUSLIFE","ZYDUSWELL"
]

def _calc_score_for_df(df):
    if df is None or len(df) < 3:
        return 30, 0, ["Data kam hai"]
    closes = df["Close"].tail(3).tolist()
    vols = df["Volume"].tail(3).tolist() if "Volume" in df else [1,1,1]
    avg_vol = float(df["Volume"].mean()) if "Volume" in df and len(df)>0 else 1
    vol_spike = vols[-1]/avg_vol if avg_vol else 1
    # VWAP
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
    # Gap / Momentum bonus
    try:
        move = float(df["Close"].iloc[-1] - df["Close"].iloc[-3])
        if abs(move) > 0:
            score += 5 if move>0 else -2
    except Exception:
        move = 0
    score = max(0, min(100, score))
    # 100% tabhi jab sab perfect ho
    if score >= 92 and vol_spike>1.8 and price>vwap and closes[-1]>closes[-2]>closes[-3]:
        score = 100
    return score, vwap, reasons

def track_all_stocks():
    # Batch download - 200+ ko ek saath laayega, fast
    tickers = [f"{s}.NS" for s in FNO_STOCKS]
    results = []
    try:
        # 1 din ka 5m data batch me
        data = yf.download(tickers, period="1d", interval="5m", group_by="ticker", auto_adjust=False, progress=False, threads=True)
    except Exception as e:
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
