# token_storage.py - Token 24 Ghante Browser me Save rahega
# Kaam: Ek baar Token daal diya to 24 ghante tak us Device ke Browser me save rahega.
# Dobara khologe to Token mangega nahi, khud load ho jayega.
# Ye localStorage use karta hai - Token GitHub ya Server par save nahi hota, sirf tumhare Browser me.

import streamlit.components.v1 as components

def token_storage_box():
    html_code = """
    <div style="font-family:sans-serif; background:#1A1E2E; padding:14px; border-radius:12px; color:white;">
      <b>🔑 IND Money Token - 24 Ghante Save</b><br>
      <span style="font-size:13px; color:#ccc;">Ek baar daalo, 24 ghante tak isi Device me save rahega. Dobara nahi mangega.</span><br><br>
      <input id="indToken" type="password" placeholder="IND Money Token yahan daalo" style="width:100%; padding:10px; border-radius:8px; border:1px solid #333; background:#0E1117; color:white;" />
      <br><br>
      <button onclick="saveToken()" style="width:100%; padding:10px; border-radius:8px; background:#00C853; color:white; border:none; font-weight:bold; cursor:pointer;">💾 Token Save Karo - 24 Ghante ke liye</button>
      <button onclick="clearToken()" style="width:100%; padding:8px; margin-top:8px; border-radius:8px; background:#333; color:white; border:none; cursor:pointer;">🗑️ Token Hatao</button>
      <p id="msg" style="font-size:13px; margin-top:10px;"></p>
      <script>
        function saveToken(){
          var t = document.getElementById('indToken').value;
          if(!t){ document.getElementById('msg').innerHTML = '⚠️ Pehle Token daalo'; return; }
          var expiry = Date.now() + 24*60*60*1000; // 24 ghante
          localStorage.setItem('IND_TOKEN', t);
          localStorage.setItem('IND_TOKEN_EXPIRY', expiry);
          document.getElementById('msg').innerHTML = '✅ Token save ho gaya! 24 ghante tak isi Browser me rahega. Ab app ko refresh karo, Token dobara nahi mangega.';
        }
        function clearToken(){
          localStorage.removeItem('IND_TOKEN');
          localStorage.removeItem('IND_TOKEN_EXPIRY');
          document.getElementById('indToken').value = '';
          document.getElementById('msg').innerHTML = '🗑️ Token hata diya gaya';
        }
        // Page khulte hi check karo - agar Token save hai aur 24 ghante pure nahi hue to dikhao
        window.onload = function(){
          var saved = localStorage.getItem('IND_TOKEN');
          var exp = localStorage.getItem('IND_TOKEN_EXPIRY');
          if(saved && exp && Date.now() < parseInt(exp)){
            var leftHrs = Math.round((parseInt(exp) - Date.now())/3600000);
            document.getElementById('msg').innerHTML = '✅ Token pehle se save hai! Bacha hua time: ' + leftHrs + ' ghante. Dobara dalne ki zaroorat nahi.';
            document.getElementById('indToken').value = saved;
          } else if(saved && exp && Date.now() >= parseInt(exp)){
            localStorage.removeItem('IND_TOKEN');
            localStorage.removeItem('IND_TOKEN_EXPIRY');
            document.getElementById('msg').innerHTML = '⏰ 24 ghante pure ho gaye, Token expire ho gaya. Dobara daalo.';
          }
        }
      </script>
    </div>
    """
    components.html(html_code, height=260)

def token_help_text():
    return "Token sirf tumhare Browser ke localStorage me save hota hai, GitHub ya Server par nahi. 24 ghante baad apne aap expire ho jayega."
