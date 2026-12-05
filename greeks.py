# greeks.py - Option Greeks - Black-Scholes
# Delta, Theta, Gamma, Vega, Rho - jo aapne "Theta Delta se lekar Gamma" bola tha, wahi hai
import math

def _norm_cdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))

def _norm_pdf(x):
    return math.exp(-0.5 * x*x) / math.sqrt(2*math.pi)

def all_greeks(S, K, T_days, r=0.06, sigma=0.18, option_type="CE"):
    if T_days <= 0:
        T_days = 1
    T = T_days / 365
    if S <= 0 or K <= 0 or sigma <= 0:
        return {"Delta":0,"Gamma":0,"Theta":0,"Vega":0,"Rho":0}
    d1 = (math.log(S/K) + (r + 0.5*sigma**2)*T) / (sigma*math.sqrt(T))
    d2 = d1 - sigma*math.sqrt(T)
    pdf = _norm_pdf(d1)
    if option_type == "CE":
        delta = _norm_cdf(d1)
        theta = (-(S*pdf*sigma)/(2*math.sqrt(T)) - r*K*math.exp(-r*T)*_norm_cdf(d2)) / 365
        rho = (K*T*math.exp(-r*T)*_norm_cdf(d2)) / 100
    else:
        delta = _norm_cdf(d1) - 1
        theta = (-(S*pdf*sigma)/(2*math.sqrt(T)) + r*K*math.exp(-r*T)*(1-_norm_cdf(d2))) / 365
        rho = (-K*T*math.exp(-r*T)*(1-_norm_cdf(d2))) / 100
    gamma = pdf / (S * sigma * math.sqrt(T))
    vega = (S * pdf * math.sqrt(T)) / 100
    return {"Delta": round(delta,3), "Gamma": round(gamma,4), "Theta": round(theta,3),
            "Vega": round(vega,3), "Rho": round(rho,3)}

def explain_greeks():
    return {
        "Delta": "Price 100 Rs badhe to Option kitna badhega. 0.5 Delta = 50 Rs.",
        "Theta": "Roz kitna premium ghatega (Time Decay). Buyer ka dushman, Seller ka dost.",
        "Gamma": "Delta kitni tezi se badlega. Expiry ke paas Gamma bahut tez hota hai.",
        "Vega": "Volatility 1% badhe to premium kitna badhega.",
        "Rho": "Interest rate ka asar - Intraday me kam matter karta hai.",
    }
