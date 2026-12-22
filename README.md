# F&O Paper Scanner v3 (Fast Cache + Auto-Learning + GitHub CSV)

## Naye Upgrades (v3)
1. **Clean Login (Sirf INDmoney Token):** UI mein GitHub secret bilkul nahi dikhega. GitHub credentials seedha Streamlit `secrets.toml` se load honge.
2. **Fast Incremental Loading:**
   - Purane scan results, signals, paper trades, universe aur pichhle candles GitHub cache (`data/`) se turant load hote hain.
   - Scan dabane par sirf aaj ke / naye missing candles download hote hain — poora data bar-bar download nahi hota.
3. **Background Auto-Learning Engine:**
   - Background worker har kuch minute mein open signals ka live LTP check karta hai, SL/TP hit detect karta hai, P&L update karta hai aur `data/learning_model.json` ko retrain karke GitHub par sync karta hai.
4. **Improved Accuracy:**
   - 5m + 15m Multi-Timeframe (MTF) trend confirmation (bina extra API call ke), ADX trend strength, VWAP overextension filter, candle strength, minimum Delta 0.30 & liquidity filter, aur learned score adjustment.

## Streamlit Cloud Secrets Setup
Manage app -> Settings -> Secrets:
```toml
GITHUB_TOKEN = "your_token_with_contents_read_write"
GITHUB_REPO = "shyammishra001/smart-ai"
GITHUB_BRANCH = "main"
```
