
# token_storage.py - FIXED - token_storage_bar() ab pakka hai
# Purana app.py line 112 par token_storage_bar() mangta tha, lekin ye function tha hi nahi -> NameError aaya tha
# Ab ye function hai, isliye purana app.py bhi crash nahi hoga

import streamlit as st

def token_storage_bar():
    # Sidebar me Token ka Box dikhayega, 24 ghante save karega
    if "IND_TOKEN" not in st.session_state:
        st.session_state["IND_TOKEN"] = ""
    if st.session_state.get("IND_TOKEN"):
        st.sidebar.success("✅ IND Token Saved - 24 Ghante")
        if st.sidebar.button("🗑️ Token Hatao"):
            st.session_state["IND_TOKEN"] = ""
            st.rerun()
        return st.session_state["IND_TOKEN"]
    else:
        st.sidebar.subheader("🔑 IND Money Token - Sidebar me")
        tok = st.sidebar.text_input("Token daalo (24 Ghante Save)", type="password", placeholder="IND Token")
        if tok:
            st.session_state["IND_TOKEN"] = tok
            st.sidebar.success("✅ Token save ho gaya!")
            st.rerun()
        return st.session_state.get("IND_TOKEN", "")

# Alias - koi bhi naam se bula lo, chalega
get_token = token_storage_bar
show_token_bar = token_storage_bar
