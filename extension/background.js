// 페이지 스크립트가 모은 대화를 로컬 펫(127.0.0.1:47321)에 전달 + "최근 대화 동기화"(앱/모바일에서 한 대화 따라오기)
const PET = "http://127.0.0.1:47321";
// 펫은 요청 하나를 2MB 까지만 받음 → 그보다 넉넉히 작게 나눠 보냄. 글자 수가 아니라 실제로 보내는 바이트로 잼 (한글은 글자당 3바이트)
const MAX_BYTES = 1500000;
const enc = new TextEncoder();

function split(messages) {
  const out = [];
  let cur = [], size = 0;
  for (const m of messages || []) {
    const n = enc.encode(JSON.stringify(m)).length + 1;
    if (cur.length && size + n > MAX_BYTES) { out.push(cur); cur = []; size = 0; }
    cur.push(m);
    size += n;
  }
  if (cur.length) out.push(cur);
  return out;
}

function post(payload) {
  return fetch(PET + "/ingest", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) })
    .then(r => r.json().catch(() => ({ ok: false, error: "HTTP " + r.status })));
}

function failed(error) {
  chrome.storage.local.set({ lastErr: String(error), lastErrAt: Date.now() });
  return { ok: false, error: String(error) };
}

// 묶음을 차례로 보냄. 하나라도 거절되면 거기서 멈추고 실패로 알림 (이미 받은 묶음은 펫이 다시 받아도 중복으로 걸러 냄)
async function ingest(payload) {
  let added = 0;
  try {
    for (const part of split(payload.messages)) {
      const j = await post({ ...payload, messages: part });
      // 펫이 받았다고 답했을 때만 성공 (거절 응답도 JSON 이라 그냥 넘기면 성공처럼 보임)
      if (!j || !j.ok) return failed((j && j.error) || "rejected");
      added += j.new || 0;
    }
  } catch (e) {
    return failed(e);
  }
  chrome.storage.local.set({ lastOk: Date.now(), lastNew: added });
  return { ok: true, new: added };
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg) return;
  if (msg.type === "ingest") {
    ingest(msg.payload).then(sendResponse);
    return true;
  }
  if (msg.type === "ping") {
    fetch(PET + "/ping").then(r => r.json()).then(sendResponse).catch(e => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg.type === "syncRecent") {
    syncRecent(msg.tabId, msg.limit || 10).then(sendResponse).catch(e => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
});

const sleep = ms => new Promise(r => setTimeout(r, ms));
function send(tabId, m) { return new Promise(res => chrome.tabs.sendMessage(tabId, m, r => res(chrome.runtime.lastError ? null : r))); }

// 현재 탭(chatgpt.com/claude.ai)의 사이드바에서 아직 안 가져온 대화를 백그라운드 탭으로 하나씩 열어 읽고 닫음
async function syncRecent(tabId, limit) {
  const listed = await send(tabId, { type: "listConversations" });
  if (!listed || !listed.ok) return { ok: false, error: "이 페이지는 chatgpt.com / claude.ai 가 아니에요" };
  const { synced = {} } = await chrome.storage.local.get("synced");
  const todo = listed.list.filter(c => !synced[c.id]).slice(0, limit);
  let done = 0, total = 0, failedCount = 0;
  for (const c of todo) {
    const t = await chrome.tabs.create({ url: c.url, active: false });
    let got = null;
    for (let i = 0; i < 20; i++) {            // 최대 ~15초 기다리며 페이지가 메시지를 그릴 때까지
      await sleep(750);
      got = await send(t.id, { type: "collectNow" });
      if (got && got.ok && got.messages.length) { await sleep(1500); got = await send(t.id, { type: "collectNow" }); break; }
    }
    try { await chrome.tabs.remove(t.id); } catch (e) {}
    // 실제로 읽어서 펫이 받은 대화만 '가져옴'으로 표시 (못 읽은 대화를 표시해 버리면 다시는 시도하지 않게 됨)
    let ok = false;
    if (got && got.ok && got.messages.length) {
      const j = await ingest({ source: c.url.includes("claude") ? "claude" : "chatgpt", title: c.title, messages: got.messages });
      if (j && j.ok) { total += j.new || 0; ok = true; }
    }
    if (ok) { synced[c.id] = Date.now(); done++; await chrome.storage.local.set({ synced }); }
    else failedCount++;
  }
  return { ok: true, done, total, failed: failedCount, remaining: Math.max(0, listed.list.filter(c => !synced[c.id]).length) };
}
