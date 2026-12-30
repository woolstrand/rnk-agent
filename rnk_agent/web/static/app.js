(() => {
  const STEP_POLL_MS = 1500;

  const stepListEl = document.getElementById('stepList');
  const followBtn = document.getElementById('followBtn');
  const clearHistoryBtn = document.getElementById('clearHistoryBtn');
  const followState = document.getElementById('followState');
  const loopState = document.getElementById('loopState');
  const pauseResumeBtn = document.getElementById('pauseResumeBtn');
  const overlayBtn = document.getElementById('overlayBtn');
  const emptyState = document.getElementById('emptyState');
  const mainTab = document.getElementById('mainTab');
  const debugTab = document.getElementById('debugTab');
  const tabBtns = document.querySelectorAll('.tab-btn');

  const prevFrame = document.getElementById('prevFrame');
  const currentFrame = document.getElementById('currentFrame');
  const prevFrameOffline = document.getElementById('prevFrameOffline');
  const currentFrameOffline = document.getElementById('currentFrameOffline');
  const llmErrorEl = document.getElementById('llmError');
  const parseErrorEl = document.getElementById('parseError');
  const audioOfflineEl = document.getElementById('audioOffline');
  const heardList = document.getElementById('heardList');
  const todoList = document.getElementById('todoList');
  const obsList = document.getElementById('obsList');
  const thoughtsEl = document.getElementById('thoughts');
  const reasoningEl = document.getElementById('reasoning');
  const llmReasoningMainEl = document.getElementById('llmReasoningMain');
  const commandsList = document.getElementById('commandsList');
  const systemPromptEl = document.getElementById('systemPrompt');
  const userTextEl = document.getElementById('userText');
  const rawReplyEl = document.getElementById('rawReply');
  const llmReasoningEl = document.getElementById('llmReasoning');
  const llmRawResponseEl = document.getElementById('llmRawResponse');

  let steps = [];
  let selectedId = null; // null = follow latest
  let loadedId = null;
  let activeTab = 'main';
  let loopPaused = false;
  let overlayOn = null; // unknown until the first status poll

  async function api(path) {
    const res = await fetch(path);
    if (!res.ok) throw new Error(`Request failed (${res.status})`);
    return res.json();
  }

  function updateLoopBadge() {
    loopState.textContent = loopPaused ? 'loop: paused' : 'loop: running';
    loopState.className = `badge ${loopPaused ? 'badge-error' : 'badge-ok'}`;
    pauseResumeBtn.textContent = loopPaused ? 'Resume' : 'Pause';
    overlayBtn.textContent = overlayOn === null ? 'Overlay: …' : `Overlay: ${overlayOn ? 'on' : 'off'}`;
    overlayBtn.classList.toggle('active', overlayOn === true);
  }

  async function pollLoopStatus() {
    try {
      const status = await api('/api/loop-status');
      loopPaused = !!status.paused;
      if (typeof status.overlay === 'boolean') overlayOn = status.overlay;
      updateLoopBadge();
    } catch (err) {
      // leave the last known badge state on a transient poll failure
    }
  }

  pauseResumeBtn.addEventListener('click', async () => {
    pauseResumeBtn.disabled = true;
    try {
      const res = await fetch(loopPaused ? '/api/loop/resume' : '/api/loop/pause', { method: 'POST' });
      if (!res.ok) throw new Error(`Request failed (${res.status})`);
      loopPaused = !!(await res.json()).paused;
      updateLoopBadge();
    } catch (err) {
      window.alert(`Failed to toggle the loop: ${err.message}`);
    } finally {
      pauseResumeBtn.disabled = false;
    }
  });

  overlayBtn.addEventListener('click', async () => {
    if (overlayOn === null) return;
    overlayBtn.disabled = true;
    try {
      const res = await fetch('/api/overlay', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: !overlayOn }),
      });
      if (!res.ok) throw new Error(`Request failed (${res.status})`);
      overlayOn = !!(await res.json()).overlay;
      updateLoopBadge();
    } catch (err) {
      window.alert(`Failed to switch the overlay: ${err.message}`);
    } finally {
      overlayBtn.disabled = false;
    }
  });

  function updateFollowBadge() {
    const following = selectedId === null;
    followState.textContent = following ? 'following latest' : `viewing step ${selectedId}`;
    followState.className = `badge ${following ? 'badge-ok' : 'badge-unknown'}`;
    followBtn.disabled = following;
  }

  function renderStepList() {
    stepListEl.innerHTML = '';
    for (const step of steps) {
      const li = document.createElement('li');
      li.className = 'step-item';
      if (step.id === selectedId) li.classList.add('selected');
      if (selectedId === null && step === steps[steps.length - 1]) li.classList.add('selected');
      const time = step.timestamp ? step.timestamp.split('T')[1] || step.timestamp : '';
      li.textContent = `Step ${step.iteration} — ${time}`;
      li.addEventListener('click', () => selectStep(step.id));
      stepListEl.appendChild(li);
    }
    if (selectedId === null) {
      stepListEl.scrollTop = stepListEl.scrollHeight;
    }
  }

  function selectStep(id) {
    selectedId = id;
    updateFollowBadge();
    renderStepList();
    loadStepDetail(id);
  }

  followBtn.addEventListener('click', () => {
    selectedId = null;
    updateFollowBadge();
    renderStepList();
    if (steps.length) loadStepDetail(steps[steps.length - 1].id);
  });

  clearHistoryBtn.addEventListener('click', async () => {
    const sure = window.confirm(
      'Clear all step history? This permanently deletes every logged step and frame and cannot be undone.'
    );
    if (!sure) return;

    clearHistoryBtn.disabled = true;
    try {
      const res = await fetch('/api/clear-history', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ confirm: true }),
      });
      if (!res.ok) throw new Error(`Request failed (${res.status})`);

      steps = [];
      selectedId = null;
      loadedId = null;
      updateFollowBadge();
      renderStepList();
      mainTab.classList.add('hidden');
      debugTab.classList.add('hidden');
      emptyState.classList.remove('hidden');
    } catch (err) {
      window.alert(`Failed to clear history: ${err.message}`);
    } finally {
      clearHistoryBtn.disabled = false;
    }
  });

  function applyActiveTab() {
    tabBtns.forEach((b) => b.classList.toggle('active', b.dataset.tab === activeTab));
    mainTab.classList.toggle('hidden', activeTab !== 'main');
    debugTab.classList.toggle('hidden', activeTab !== 'debug');
  }

  tabBtns.forEach((btn) => {
    btn.addEventListener('click', () => {
      activeTab = btn.dataset.tab;
      applyActiveTab();
    });
  });

  function renderList(el, items, render) {
    el.innerHTML = '';
    if (!items || !items.length) {
      const li = document.createElement('li');
      li.className = 'muted';
      li.textContent = '(none)';
      el.appendChild(li);
      return;
    }
    for (const item of items) {
      const li = document.createElement('li');
      render(li, item);
      el.appendChild(li);
    }
  }

  function setFrame(imgEl, offlineEl, relpath) {
    imgEl.src = relpath ? `/api/frames/${relpath}` : '';
    imgEl.classList.toggle('hidden', !relpath);
    offlineEl.classList.toggle('hidden', !!relpath);
  }

  function renderDetail(detail) {
    emptyState.classList.add('hidden');
    applyActiveTab();

    setFrame(prevFrame, prevFrameOffline, detail.prev_frame);
    setFrame(currentFrame, currentFrameOffline, detail.current_frame);

    llmErrorEl.textContent = detail.llm_error ? `LLM error: ${detail.llm_error}` : '';
    llmErrorEl.classList.toggle('hidden', !detail.llm_error);
    parseErrorEl.textContent = detail.parse_error ? `Parse error: ${detail.parse_error}` : '';
    parseErrorEl.classList.toggle('hidden', !detail.parse_error);

    audioOfflineEl.classList.toggle('hidden', detail.audio_connected !== false);
    renderList(heardList, detail.heard_messages, (li, msg) => {
      li.textContent = msg;
    });

    renderList(todoList, detail.todo, (li, item) => {
      li.textContent = `[${item.checked ? 'x' : ' '}] ${item.text}`;
    });

    renderList(obsList, detail.observations, (li, entry) => {
      li.innerHTML = `<strong>${entry.name}</strong> <span class="muted">(updated ${entry.updated_at})</span><br>${entry.text}`;
    });

    thoughtsEl.textContent = detail.thoughts || '(none)';
    reasoningEl.textContent = detail.reasoning || '(none)';
    llmReasoningMainEl.textContent = detail.llm_reasoning || '(none)';

    renderList(commandsList, detail.commands, (li, cmd) => {
      const status = cmd.status || 'unknown';
      li.className = `command command-${status}`;
      const params = cmd.params ? JSON.stringify(cmd.params) : '{}';
      const outcome = cmd.error ? `error: ${cmd.error}` : cmd.result ? JSON.stringify(cmd.result) : '';
      li.innerHTML = `<span class="command-status">${status}</span> <strong>${cmd.action}</strong> ${params} <span class="muted">${outcome}</span>`;
    });

    systemPromptEl.textContent = detail.system_prompt || '';
    userTextEl.textContent = detail.user_text || '';
    rawReplyEl.textContent = detail.raw_reply || '(none)';
    llmReasoningEl.textContent = detail.llm_reasoning || '(none)';
    llmRawResponseEl.textContent = detail.llm_raw_response ? JSON.stringify(detail.llm_raw_response, null, 2) : '(none)';
  }

  function renderLoadError(id, err) {
    // make failures visible instead of silently leaving the previous step's
    // data/tab on screen while the list shows a different step as selected
    loadedId = null; // allow retrying this id once it's available
    emptyState.textContent = `Could not load step ${id}: ${err.message}`;
    emptyState.classList.remove('hidden');
    mainTab.classList.add('hidden');
    debugTab.classList.add('hidden');
  }

  async function loadStepDetail(id) {
    if (id === loadedId) return;
    try {
      const detail = await api(`/api/steps/${encodeURIComponent(id)}`);
      loadedId = id;
      renderDetail(detail);
    } catch (err) {
      renderLoadError(id, err);
    }
  }

  async function pollSteps() {
    try {
      steps = await api('/api/steps');
    } catch (err) {
      return;
    }
    renderStepList();
    if (selectedId === null && steps.length) {
      await loadStepDetail(steps[steps.length - 1].id);
    }
  }

  updateFollowBadge();
  pollSteps();
  pollLoopStatus();
  setInterval(pollSteps, STEP_POLL_MS);
  setInterval(pollLoopStatus, STEP_POLL_MS);
})();
