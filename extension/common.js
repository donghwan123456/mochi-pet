// 공통: 화면에서 읽은 메시지 중 새 것만 모아서 펫에게 보냄 (2.5초 조용하면 전송)
// 개발용 확장: 펫 설정 파일의 bridge.http 를 켰을 때만 펫이 받음 (기본은 꺼져 있음)
(function () {
  const sentKeys = new Set();
  let timer = null;
  let lastTail = null;          // 마지막 assistant 메시지가 안정됐는지(스트리밍 끝) 판단용
  let sending = false;          // 보내는 중에는 겹쳐 보내지 않음
  let waiters = [];             // 보내는 중에 들어온 '지금 보내기' 요청: 끝나면 같은 결과를 알려 줌
  let fails = 0, holdUntil = 0; // 펫이 꺼져 있거나 거절하면 다시 시도하는 간격을 늘려 감 (15초 → 최대 5분)
  // 메시지 하나의 길이는 펫이 받는 길이(2000자)에 맞춤. 요청 크기(바이트)는 background.js 가 나눠서 맞춤
  const MAX_MSGS = 500, MAX_CHARS = 2000;

  // 글 전체로 구분 (앞 500자만 보면, 잠깐 멈췄다 이어진 긴 답의 완성본이 '이미 보낸 것'으로 걸러짐)
  function key(role, text) { return role + "|" + text; }
  function trim(msgs) { return msgs.slice(-MAX_MSGS).map(m => ({ role: m.role, text: m.text.slice(0, MAX_CHARS) })); }

  window.__petSync = function (source, collect, listConversations) {
    function finish(ok, done) {
      sending = false;
      if (done) done(ok);
      waiters.splice(0).forEach(w => w(ok));
    }
    function flush(done) {
      if (timer) { clearTimeout(timer); timer = null; }
      if (sending) { if (done) waiters.push(done); schedule(2500); return; }
      let msgs;
      try { msgs = collect(); } catch (e) { if (done) done(false); return; }
      const fresh = [];
      for (const m of msgs) {
        if (!m.text || m.text.length < 2) continue;
        if (sentKeys.has(key(m.role, m.text))) continue;
        fresh.push(m);
      }
      if (!fresh.length) { lastTail = null; if (done) done(true); return; }
      // 마지막 메시지가 아직 생성 중일 수 있음: 직전 검사 때와 내용이 같을 때(안정) 보냄
      const last = fresh[fresh.length - 1];
      let toSend = fresh;
      if (!done && last.role === "assistant" && msgs[msgs.length - 1].text === last.text) {
        if (lastTail !== last.text) { lastTail = last.text; toSend = fresh.slice(0, -1); schedule(2500); }
      }
      if (!toSend.length) return;
      const msg = { type: "ingest", payload: { source, title: document.title, messages: trim(toSend) } };
      sending = true;
      chrome.runtime.sendMessage(msg, r => {
        // 펫이 실제로 받았을 때만 '보냄'으로 기록. 꺼져 있거나 거절했으면 조금 뒤 다시 (그 사이 본 대화가 사라지지 않게)
        if (chrome.runtime.lastError || !r || !r.ok) {
          fails++;
          const wait = Math.min(300000, 15000 * Math.pow(2, fails - 1));
          holdUntil = Date.now() + wait;
          finish(false, done);
          schedule(wait);
          return;
        }
        fails = 0;
        holdUntil = 0;
        toSend.forEach(m => sentKeys.add(key(m.role, m.text)));
        finish(true, done);
      });
    }
    // 실패한 뒤에는 화면이 바뀌어도 정해 둔 간격이 지나기 전에는 다시 보내지 않음
    function schedule(ms) {
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => flush(), Math.max(ms || 2500, holdUntil - Date.now()));
    }
    const obs = new MutationObserver(() => schedule(2500));
    obs.observe(document.body, { childList: true, subtree: true, characterData: true });
    schedule(2500);
    chrome.runtime.onMessage.addListener((msg, s, resp) => {
      if (msg && msg.type === "flushNow") { sentKeys.clear(); lastTail = null; holdUntil = 0; flush(ok => resp({ ok })); return true; }
      else if (msg && msg.type === "listConversations") { try { resp({ ok: true, list: listConversations() }); } catch (e) { resp({ ok: false, list: [] }); } }
      else if (msg && msg.type === "collectNow") { try { resp({ ok: true, messages: trim(collect()) }); } catch (e) { resp({ ok: false, messages: [] }); } }
    });
  };
})();
