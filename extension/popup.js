const st = document.getElementById("st");
function ping() {
  chrome.runtime.sendMessage({ type: "ping" }, r => {
    if (r && r.ok) {
      chrome.storage.local.get(["lastOk", "lastNew", "lastErr", "lastErrAt"], d => {
        const when = d.lastOk ? new Date(d.lastOk).toLocaleTimeString() : "아직 없음";
        // 마지막 성공보다 나중에 난 오류가 있으면 같이 보여 줌 (연결은 되는데 펫이 거절하는 경우를 알 수 있게)
        const err = d.lastErr && (d.lastErrAt || 0) > (d.lastOk || 0)
          ? ` · 마지막 전송 실패 ${new Date(d.lastErrAt).toLocaleTimeString()}: ${String(d.lastErr).slice(0, 80)}` : "";
        st.textContent = `펫 "${r.name}" 연결됨 · 마지막 전송 ${when}` + (d.lastNew ? ` (${d.lastNew}개)` : "") + err;
      });
    } else {
      st.textContent = "펫에 연결하지 못했어요. 펫이 켜져 있는지, 펫 설정 파일의 bridge.http 가 켜져 있는지 확인하세요.";
    }
  });
}
function activeTab(cb) { chrome.tabs.query({ active: true, currentWindow: true }, tabs => tabs[0] && cb(tabs[0])); }
document.getElementById("ping").onclick = ping;
document.getElementById("flush").onclick = () => activeTab(tab => {
  chrome.tabs.sendMessage(tab.id, { type: "flushNow" }, r => {
    st.textContent = chrome.runtime.lastError ? "이 탭은 아직 준비가 안 됐어요. chatgpt.com / claude.ai 페이지를 새로고침한 뒤 다시 눌러주세요."
      : (r && r.ok) ? "보냈어요. 펫이 기억으로 정리해요." : "펫에 전달하지 못했어요. 펫이 켜져 있는지 확인하세요.";
  });
});
document.getElementById("sync").onclick = () => activeTab(tab => {
  st.textContent = "동기화 중... 탭이 잠깐씩 열렸다 닫혀요.";
  chrome.runtime.sendMessage({ type: "syncRecent", tabId: tab.id, limit: 10 }, r => {
    if (!r || !r.ok) { st.textContent = (r && r.error) || "실패했어요."; return; }
    st.textContent = `대화 ${r.done}개 가져옴, 새 메시지 ${r.total}개 전송` + (r.failed ? ` · 못 읽은 대화 ${r.failed}개` : "")
      + (r.remaining ? ` · 남은 대화 ${r.remaining}개 (다시 누르면 계속)` : " · 다 가져왔어요");
  });
});
ping();
