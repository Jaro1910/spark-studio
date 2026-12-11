(function () {
  const enc = encodeURIComponent;
  const ep = (id) => `/reklamy/episodes/${enc(id)}`;

  Object.assign(Api, {
    reklamyMeta() { return this.get('/reklamy/meta'); },
    reklamyEpisodes() { return this.get('/reklamy/episodes'); },
    reklamyCreate(name) { return this.post('/reklamy/episodes', { body: { name } }); },
    reklamyEpisode(id) { return this.get(ep(id)); },
    reklamyForm(id) { return this.get(`${ep(id)}/form`); },
    reklamyFormSave(id, body) { return this.post(`${ep(id)}/form`, { body }); },
    reklamyUpload(id, field, files) {
      const fd = new FormData();
      for (const f of files) fd.append('files', f);
      return this.postForm(`${ep(id)}/files/${enc(field)}`, fd);
    },
    reklamyDeleteFile(id, field, path) { return this.del(`${ep(id)}/files/${enc(field)}`, { path }); },
    reklamyFileUrl(id, path) { return `${apiBaseUrl()}${ep(id)}/file?path=${enc(path)}`; },
    reklamyApprove(id, card, approved) { return this.post(`${ep(id)}/approve/${enc(card)}`, { body: { approved } }); },
    reklamySetModel(id, slot, name) { return this.post(`${ep(id)}/model`, { body: { slot, name } }); },
    reklamyCuts(id) { return this.get(`${ep(id)}/cuts`); },
    reklamyCutsSave(id, video, whisper, fragments) {
      return this.post(`${ep(id)}/cuts`, { body: { video, whisper, fragments } });
    },
    reklamyAnalysisSave(id, video, fragmentId, analysis) {
      return this.post(`${ep(id)}/cuts/analysis`, { body: { video, fragment_id: fragmentId, analysis } });
    },
    reklamyRunK2(id, { only = [], force = false } = {}) { return this.post(`${ep(id)}/run/k2`, { body: { only, force } }); },
    reklamyUnderstanding(id) { return this.get(`${ep(id)}/understanding`); },
    reklamyResearchSet(id, enabled) { return this.post(`${ep(id)}/understanding/research`, { body: { enabled } }); },
    reklamyAnswersSave(id, answers) { return this.post(`${ep(id)}/understanding/answers`, { body: { answers } }); },
    reklamyRunK3(id) { return this.post(`${ep(id)}/run/k3`, { body: {} }); },
    reklamyHooks() { return this.get('/reklamy/hooks'); },
    reklamyHooksSave(hooks) { return this.post('/reklamy/hooks', { body: { hooks } }); },
    reklamyConcepts(id) { return this.get(`${ep(id)}/concepts`); },
    reklamyConceptEdit(id, cid, fields) { return this.post(`${ep(id)}/concepts/${enc(cid)}`, { body: { fields } }); },
    reklamyConceptDelete(id, cid) { return this.del(`${ep(id)}/concepts/${enc(cid)}`); },
    reklamyConceptChoose(id, cid) { return this.post(`${ep(id)}/concepts/choose`, { body: { concept: cid } }); },
    reklamyRunK4(id, body) { return this.post(`${ep(id)}/run/k4`, { body }); },
    reklamyScripts(id) { return this.get(`${ep(id)}/scripts`); },
    reklamyScriptEdit(id, sid, script) { return this.post(`${ep(id)}/scripts/${enc(sid)}`, { body: { script } }); },
    reklamyScriptDelete(id, sid) { return this.del(`${ep(id)}/scripts/${enc(sid)}`); },
    reklamyScriptChoose(id, sid) { return this.post(`${ep(id)}/scripts/choose`, { body: { script: sid } }); },
    reklamyRunK5(id, body) { return this.post(`${ep(id)}/run/k5`, { body }); },
    reklamyCast(id) { return this.get(`${ep(id)}/cast`); },
    reklamyCastPrompt(id, character, prompt) { return this.post(`${ep(id)}/cast/prompt`, { body: { character, prompt } }); },
    reklamyCastChoose(id, character, file) { return this.post(`${ep(id)}/cast/choose`, { body: { character, file } }); },
    reklamyCastDelete(id, character, file) { return this.post(`${ep(id)}/cast/delete`, { body: { character, file } }); },
    reklamyCastOwn(id, character, files) {
      const fd = new FormData();
      [...files].forEach(f => fd.append('files', f));
      return this.postForm(`${ep(id)}/cast/own?character=${encodeURIComponent(character)}`, fd);
    },
    reklamyCastActorPhoto(id, character) { return this.post(`${ep(id)}/cast/actor_photo`, { body: { character } }); },
    reklamyCastRecrop(id, character, file, x, y) { return this.post(`${ep(id)}/cast/recrop`, { body: { character, file, x, y } }); },
    reklamyCastCount(id, count) { return this.post(`${ep(id)}/cast/count`, { body: { count } }); },
    reklamyRunK6(id, body) { return this.post(`${ep(id)}/run/k6`, { body }); },
    reklamyAudio(id) { return this.get(`${ep(id)}/audio`); },
    reklamyAudioVoice(id, who, type, name) { return this.post(`${ep(id)}/audio/voice`, { body: { who, type, name } }); },
    reklamyAudioScene(id, scene, tone, ttsText) { return this.post(`${ep(id)}/audio/scene`, { body: { scene, tone, tts_text: ttsText } }); },
    reklamyAudioNames(id, names) { return this.post(`${ep(id)}/audio/names`, { body: { names } }); },
    reklamyAudioMusicPrompt(id, prompt) { return this.post(`${ep(id)}/audio/music_prompt`, { body: { prompt } }); },
    reklamyAudioMusicFile(id, file) {
      const fd = new FormData();
      fd.append('file', file);
      return this.postForm(`${ep(id)}/audio/music_file`, fd);
    },
    reklamyRunK7(id, body) { return this.post(`${ep(id)}/run/k7`, { body }); },
    reklamyFrames(id) { return this.get(`${ep(id)}/frames`); },
    reklamyFrameScene(id, body) { return this.post(`${ep(id)}/frames/scene`, { body }); },
    reklamyMemory(id) { return this.get(`${ep(id)}/memory`); },
    reklamyMemoryAdd(id, text, card) { return this.post(`${ep(id)}/memory/notes`, { body: { text, card } }); },
    reklamyMemorySet(id, noteId, body) { return this.post(`${ep(id)}/memory/notes/${encodeURIComponent(noteId)}`, { body }); },
    reklamyFrameOwn(id, scene, file) {
      const fd = new FormData();
      fd.append('file', file);
      return this.postForm(`${ep(id)}/frames/own?scene=${encodeURIComponent(scene)}`, fd);
    },
    reklamyFrameRecrop(id, scene, file, x, y) { return this.post(`${ep(id)}/frames/recrop`, { body: { scene, file, x, y } }); },
    reklamyFrameChoose(id, scene, file) { return this.post(`${ep(id)}/frames/choose`, { body: { scene, file } }); },
    reklamyFrameApprove(id, scene, approved) { return this.post(`${ep(id)}/frames/approve`, { body: { scene, approved } }); },
    reklamyFrameMotion(id, scene, prompt) { return this.post(`${ep(id)}/frames/motion`, { body: { scene, prompt } }); },
    reklamyFrameDelete(id, scene, file) { return this.post(`${ep(id)}/frames/delete`, { body: { scene, file } }); },
    reklamyRunK8(id, body) { return this.post(`${ep(id)}/run/k8`, { body }); },
    reklamyVideo(id) { return this.get(`${ep(id)}/video`); },
    reklamyRunK9(id, body) { return this.post(`${ep(id)}/run/k9`, { body }); },
    reklamyMontage(id) { return this.get(`${ep(id)}/montage`); },
    reklamyMontageSave(id, body) { return this.post(`${ep(id)}/montage`, { body }); },
    async reklamyMontagePreview(id, section, style, text) {
      const res = await fetch(`${apiBaseUrl()}${ep(id)}/montage/preview`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ section, style, text }),
      });
      if (!res.ok) throw new Error(`podgląd: HTTP ${res.status} ${await res.text()}`);
      return URL.createObjectURL(await res.blob());
    },
    async _reklamyPng(url, body, what) {
      const res = await fetch(`${apiBaseUrl()}${url}`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      });
      if (!res.ok) throw new Error(`${what}: HTTP ${res.status} ${await res.text()}`);
      return URL.createObjectURL(await res.blob());
    },
    reklamyMontageWatermark(id, watermark) { return this._reklamyPng(`${ep(id)}/montage/watermark_preview`, { watermark }, 'znak wodny'); },
    reklamyMontageSticker(id, scene, stickers, t) { return this._reklamyPng(`${ep(id)}/montage/sticker_preview`, { scene, stickers, t }, 'grafiki'); },
    reklamyMontageAsset(id, file) {
      const fd = new FormData();
      fd.append('file', file);
      return this.postForm(`${ep(id)}/montage/asset`, fd);
    },
    async reklamyMontageFrame(id, scene, framing) {
      const res = await fetch(`${apiBaseUrl()}${ep(id)}/montage/frame`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ scene, framing }),
      });
      if (!res.ok) throw new Error(`kadr: HTTP ${res.status} ${await res.text()}`);
      return URL.createObjectURL(await res.blob());
    },
    reklamyRunK10(id) { return this.post(`${ep(id)}/run/k10`, { body: {} }); },
  });

  function el(tag, props = {}, html) {
    const node = Object.assign(document.createElement(tag), props);
    if (html !== undefined) node.innerHTML = html;
    return node;
  }

  function empty(container, text) {
    container.innerHTML = '';
    container.appendChild(el('div', { className: 'panel-empty', textContent: text }));
  }

  function approvalCard({ episodeId, card, approvedAt, hint, onChange, before }) {
    const box = makeCard('Zatwierdzenie');
    box.appendChild(el('div', { className: 'field-hint', textContent: approvedAt
      ? `Zatwierdzone ${approvedAt}. Każda zmiana w tej karcie cofa zatwierdzenie tej i kolejnych kart.` : hint }));
    const row = el('div', { className: 'btn-row' });
    const btn = el('button', { className: `btn ${approvedAt ? '' : 'btn--primary'}`,
      textContent: approvedAt ? 'Cofnij zatwierdzenie' : 'Zatwierdź' });
    btn.addEventListener('click', async () => {
      try {
        if (!approvedAt && before) await before();
        await Api.reklamyApprove(episodeId, card, !approvedAt);
        onChange();
      } catch (err) { toastError(err); }
    });
    row.appendChild(btn);
    if (approvedAt) row.insertAdjacentHTML('beforeend', '<span class="tag tag--ok">zatwierdzone</span>');
    box.appendChild(row);
    return box;
  }

  async function modelSelect(episodeId, episode, slot, label) {
    const f = el('div', { className: 'field' }, `<label>${escapeHtml(label)}</label>`);
    const sel = el('select');
    let models = [];
    try { models = await Api.llmModels(); } catch {  }
    const current = (episode.models || {})[slot] || '';
    sel.innerHTML = '<option value="">— wybierz model —</option>'
      + models.map(m => `<option value="${escapeHtml(m)}">${escapeHtml(m)}</option>`).join('');
    if (current && !models.includes(current)) {
      sel.insertAdjacentHTML('beforeend', `<option value="${escapeHtml(current)}">${escapeHtml(current)} (brak w Ollamie)</option>`);
    }
    sel.value = current;
    sel.addEventListener('change', async () => {
      try { await Api.reklamySetModel(episodeId, slot, sel.value || null); toast('Model zapisany.', 'ok'); }
      catch (err) { toastError(err); }
    });
    f.appendChild(sel);
    if (!models.length) f.appendChild(el('div', { className: 'field-hint', textContent: 'Ollama nie zwróciła listy modeli — czy działa?' }));
    return f;
  }

  function jobCard({ episodeId, phase, title, help, buttons, onDone }) {
    const card = makeCard(title);
    if (help) card.appendChild(el('div', { className: 'field-hint', textContent: help }));
    const row = el('div', { className: 'btn-row' });
    const status = el('span');
    const log = makeLogBox(`log-${phase}`);
    const btns = [];
    const onUpdate = (job) => { status.innerHTML = statusTag(job.status); updateLogBox(log, job); };
    const finish = (job) => {
      btns.forEach(b => { b.disabled = false; });
      toast(job.status === 'done' ? `${title}: gotowe.` : `${title}: błąd — zobacz log.`, job.status === 'done' ? 'ok' : 'error');
      if (onDone) onDone(job);
    };
    const launch = async (start) => {
      btns.forEach(b => { b.disabled = true; });
      try {
        const job = await start();
        onUpdate(job);
        finish(job.status === 'running' ? await pollJobUntilDone(job.job_id, onUpdate) : job);
      } catch (err) {
        btns.forEach(b => { b.disabled = false; });
        toastError(err);
      }
    };
    for (const spec of buttons) {
      const b = el('button', { className: `btn ${spec.primary ? 'btn--primary' : ''}`, textContent: spec.label });
      b.addEventListener('click', () => launch(spec.start));
      btns.push(b);
      row.appendChild(b);
    }
    row.appendChild(status);
    card.append(row, log);
    Api.jobs(episodeId).then((jobs) => {
      const latest = (jobs || []).find(j => j.phase === phase);
      if (!latest) return;
      onUpdate(latest);
      if (latest.status === 'running') {
        btns.forEach(b => { b.disabled = true; });
        pollJobUntilDone(latest.job_id, onUpdate).then(finish).catch(toastError);
      }
    }).catch(() => {  });
    return { card, run: (start) => { card.scrollIntoView({ behavior: 'smooth' }); return launch(start); } };
  }

  window.ReklamyUI = { el, empty, approvalCard, modelSelect, jobCard };
})();
