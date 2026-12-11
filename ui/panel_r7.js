(function () {
  const container = document.getElementById('panel-r7');

  let currentEpisodeId = null;

  const SECTION_META = {
    subtitles: { label: 'Napisy scen zwykłych', sample: 'Trzy slowa naraz' },
    intro: { label: 'Napisy klipu tytułowego', sample: 'Pytanie z hooka' },
    cta: { label: 'Napisy klipu CTA + adres strony', sample: 'example.co.uk' },
  };
  const els = {};
  let fontOptionsHtml = '<option value="">— automatyczna —</option>';
  let stylesDict = {};

  function fieldsFor(name) {
    const look = `
      <div class="btn-row">
        <label>czcionka <select data-f="font_path" style="max-width:240px;"></select></label>
        <label>rozmiar <input type="number" data-f="font_size" min="12" max="160" style="width:70px;"></label>
      </div>
      <div class="btn-row">
        <label>tekst <input type="color" data-f="text_color" style="width:48px;padding:2px;"></label>
        <label>obwódka <input type="color" data-f="outline_color" style="width:48px;padding:2px;"></label>
        <label>grubość <input type="number" data-f="outline_width" min="0" max="24" style="width:60px;" title="0 = automatycznie (rozmiar/12)"></label>
        <label><input type="checkbox" data-f="glow"> poświata</label>
        <label>kolor <input type="color" data-f="glow_color" style="width:48px;padding:2px;"></label>
        <label>promień <input type="number" data-f="glow_radius" min="0" max="60" style="width:60px;" title="0 = automatycznie (rozmiar/5)"></label>
      </div>`;
    const anim = `
      <div class="btn-row">
        <label>styl <select data-f="style"></select></label>
        <label>słów w grupie <input type="number" data-f="words_per_group" min="1" max="8" style="width:60px;"></label>
        <label>pozycja <select data-f="position">
          <option value="bottom">dół</option><option value="center">środek</option><option value="top">góra</option>
        </select></label>
        <label>korekta Y <input type="number" data-f="y_offset_pct" step="0.01" min="-0.4" max="0.4" style="width:70px;"></label>
      </div>`;
    if (name === 'subtitles') return look + anim;
    const url = name === 'cta' ? `
      <div class="btn-row">
        <label>adres strony — pozycja (% wys.) <input type="number" data-f="url_bottom_pct" step="0.01" min="0" max="0.95" style="width:70px;"></label>
        <label>rozmiar adresu <input type="number" data-f="url_font_size" min="12" max="120" style="width:70px;"></label>
      </div>` : '';
    return look + anim + `
      <div class="btn-row">
        <label>obrót ° <input type="number" data-f="rotation" step="1" min="-90" max="90" style="width:70px;" title="-90..90 stopni"></label>
      </div>` + url;
  }

  function buildTextSections(container) {
    for (const [name, meta] of Object.entries(SECTION_META)) {
      const card = makeCard(meta.label);
      const body = document.createElement('div');
      body.innerHTML = fieldsFor(name);
      card.appendChild(body);
      const img = document.createElement('img');
      img.style.cssText = 'display:block;margin:8px 0;width:100%;max-width:360px;'
        + 'aspect-ratio:720/260;object-fit:contain;border-radius:6px;background:#222;';
      card.appendChild(img);
      const row = document.createElement('div');
      row.className = 'btn-row';
      row.innerHTML = `<button class="btn btn--primary" data-save="${name}">Zapisz</button>
        <span class="field-hint" data-hint="${name}"></span>`;
      card.appendChild(row);
      container.appendChild(card);

      els[name] = { _preview: img, _hint: row.querySelector('[data-hint]') };
      for (const input of body.querySelectorAll('[data-f]')) {
        els[name][input.dataset.f] = input;
        input.addEventListener('change', () => refreshPreview(name));
        input.addEventListener('input', () => refreshPreview(name));
      }
      row.querySelector('[data-save]').addEventListener('click', (e) => saveSection(name, e.target));
    }
    const reset = document.createElement('div');
    reset.className = 'btn-row';
    reset.innerHTML = '<button class="btn" id="r7-text-reset">Wróć do ustawień z configu (wszystkie sekcje)</button>';
    container.appendChild(reset);
    reset.querySelector('button').addEventListener('click', resetSections);
  }

  function readSection(name) {
    const out = {};
    for (const [key, input] of Object.entries(els[name])) {
      if (key.startsWith('_')) continue;
      if (input.type === 'checkbox') out[key] = Boolean(input.checked);
      else if (input.type === 'number') out[key] = Number(input.value) || 0;
      else out[key] = input.value;
    }
    return out;
  }

  function refreshPreview(name) {
    const v = readSection(name);
    els[name]._preview.src = Api.reelsSubtitlePreviewUrl({
      text: SECTION_META[name].sample,
      font_path: v.font_path, font_size: v.font_size,
      text_color: v.text_color, outline_color: v.outline_color,
      outline_width: v.outline_width, glow: v.glow,
      glow_color: v.glow_color, glow_radius: v.glow_radius,
      rotation: v.rotation ?? 0,
    });
    if (name === 'subtitles' && els.subtitles.style) {
      els.subtitles._hint.textContent = stylesDict[v.style] || '';
    }
  }


  async function loadTextSections() {
    if (!currentEpisodeId) return;
    let data;
    try {
      data = await Api.reelsSubtitlesGet(currentEpisodeId);
    } catch (err) { toastError(err); return; }
    stylesDict = data.styles || {};
    if (fontOptionsHtml.indexOf('<option value="C') === -1) {
      try {
        const { fonts, skipped } = await Api.reelsFonts();
        fontOptionsHtml = '<option value="">— automatyczna —</option>'
          + fonts.map(f => `<option value="${escapeHtml(f.path)}">${escapeHtml(f.name)}</option>`).join('');
        if (skipped) toast(`Pominięto ${skipped} czcionek, których nie da się użyć.`, 'warn');
      } catch (_) {  }
    }
    for (const name of Object.keys(SECTION_META)) {
      const v = (data.effective || {})[name] || {};
      const set = els[name];
      if (set.font_path) set.font_path.innerHTML = fontOptionsHtml;
      if (set.style) {
        set.style.innerHTML = Object.keys(stylesDict)
          .map(k => `<option value="${k}">${k}</option>`).join('');
      }
      for (const [key, input] of Object.entries(set)) {
        if (key.startsWith('_') || v[key] === undefined) continue;
        if (input.type === 'checkbox') input.checked = Boolean(v[key]);
        else input.value = v[key];
      }
      refreshPreview(name);
    }
  }

  async function saveSection(name, button) {
    if (!currentEpisodeId) { toast('Wybierz odcinek Rolki w pickerze u góry.', 'warn'); return; }
    setBusy(button, true, 'Zapisuję…');
    try {
      const settings = {};
      for (const key of Object.keys(SECTION_META)) settings[key] = readSection(key);
      await Api.reelsSubtitlesSet(currentEpisodeId, settings);
      toast(`${SECTION_META[name].label}: zapisane — obowiązuje przy następnym montażu.`, 'ok');
    } catch (err) {
      toastError(err);
    } finally {
      setBusy(button, false);
    }
  }

  async function resetSections(e) {
    if (!currentEpisodeId) return;
    setBusy(e.target, true, 'Czyszczę…');
    try {
      await Api.reelsSubtitlesSet(currentEpisodeId, {});
      await loadTextSections();
      toast('Wrócono do ustawień z configu.', 'ok');
    } catch (err) {
      toastError(err);
    } finally {
      setBusy(e.target, false);
    }
  }

  function render() {
    container.innerHTML = '';
    buildClearCard(container, 'R7', () => currentEpisodeId, { idPrefix: 'clr-r7' });

    const runCard = makeCard('Montaż');
    runCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Wymaga R6 (klipy) i R4 (audio). Napisy, rozdzielczość finalna '
        + 'i czasy intro/CTA: config, sekcja reels_assembly.',
    }));
    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <select id="r7-candidate"><option value="">wszyscy zatwierdzeni</option></select>
      <button class="btn btn--primary" id="r7-run-full">Zmontuj całość</button>
      <button class="btn" id="r7-run-scenes">Tylko segmenty scen</button>
      <label><input type="checkbox" id="r7-noresume"> przebuduj istniejące</label>
      <button class="btn btn--icon" id="r7-refresh" title="Odśwież">⟳</button>
      <span id="r7-run-status"></span>`;
    runCard.appendChild(runRow);
    const log = makeLogBox('r7-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    buildTextSections(container);

    const list = document.createElement('div');
    list.id = 'r7-list';
    container.appendChild(list);

    buildRunAllCard(container, () => currentEpisodeId, { idPrefix: 'r7-all' });

    const candidateSelect = document.getElementById('r7-candidate');
    const fullButton = document.getElementById('r7-run-full');
    const statusSpan = document.getElementById('r7-run-status');

    async function refreshCandidateSelect() {
      const previous = candidateSelect.value;
      candidateSelect.innerHTML = '<option value="">wszyscy zatwierdzeni</option>';
      if (!currentEpisodeId) return;
      try {
        const data = await Api.reelsCandidates(currentEpisodeId);
        for (const cand of (data.candidates || [])) {
          const opt = document.createElement('option');
          opt.value = cand.id;
          const status = cand.production_status === 'approved' ? '\u2713' : cand.production_status;
          opt.textContent = `${cand.id} — ${cand.title} [${status}]`;
          candidateSelect.appendChild(opt);
        }
        if (previous) candidateSelect.value = previous;
      } catch (_) {  }
    }

    async function renderList() {
      list.innerHTML = '';
      if (!currentEpisodeId) {
        list.innerHTML = '<div class="panel-empty">Wybierz odcinek Rolki w pickerze u góry.</div>';
        return;
      }
      let data;
      try {
        data = await Api.reelsCandidates(currentEpisodeId);
      } catch (err) {
        list.innerHTML = `<div class="panel-empty">${escapeHtml(err.message)}</div>`;
        return;
      }
      const cands = (data.candidates || []).filter(c => (c.scenes || []).length);
      if (!cands.length) {
        list.innerHTML = '<div class="panel-empty">Brak scen — zacznij od R1.</div>';
        return;
      }
      for (const cand of cands) {
        const scenes = cand.scenes || [];
        const ready = scenes.filter(s => s.has_segment).length;
        const card = makeCard(
          `${cand.id} — ${cand.title} (segmenty: ${ready}/${scenes.length})`);

        if (cand.has_final) {
          const finalRow = document.createElement('div');
          finalRow.className = 'field';
          finalRow.innerHTML = `
            <label>Gotowa rolka <span class="tag">final</span></label>
            <video controls preload="none"
                   style="display:block;margin:4px 0;max-width:260px;border-radius:6px;"
                   src="${Api.reelsFinalUrl(currentEpisodeId, cand.id)}"></video>`;
          card.appendChild(finalRow);
        }

        for (const scene of scenes) {
          const row = document.createElement('div');
          row.className = 'field';
          const clips = (scene.clips || []).length;
          const video = scene.has_segment
            ? `<video controls preload="none"
                   style="display:block;margin:4px 0;max-width:200px;border-radius:6px;"
                   src="${Api.reelsSegmentUrl(currentEpisodeId, cand.id, scene.id)}"></video>`
            : '<em>brak segmentu</em>';
          row.innerHTML = `
            <label>${escapeHtml(scene.id)} [${escapeHtml(scene.scene_intent || '?')}]
              <span class="tag">${clips} clip/y \u2192 1 scena</span>
              <span class="tag">${escapeHtml(String(scene.duration_s))}s</span></label>
            <div class="field-hint">${escapeHtml(scene.narration_text_en || '')}</div>
            ${video}
            <div class="btn-row">
              <button class="btn" data-cand="${escapeHtml(cand.id)}"
                      data-scene="${escapeHtml(scene.id)}">Zmontuj scenę</button>
            </div>`;
          card.appendChild(row);
        }
        card.addEventListener('click', async (e) => {
          const btn = e.target.closest('button[data-scene]');
          if (!btn) return;
          await startRun(
            { candidate_id: btn.dataset.cand, only_scene: btn.dataset.scene, no_resume: true },
            btn,
          );
        });
        list.appendChild(card);
      }
    }

    function handleJobOutcome(job) {
      if (job.status === 'done') {
        toast('R7 zakończone.', 'ok');
        renderList();
      } else {
        toastError(new Error(job.error || 'R7 zakończone błędem — sprawdź log.'));
      }
    }

    async function attachToRunningR7() {
      if (!currentEpisodeId) return;
      setBusy(fullButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('R7', currentEpisodeId, (j) => {
        statusSpan.innerHTML = statusTag(j.status);
        updateLogBox(log, j);
      });
      if (resumed === null) { setBusy(fullButton, false); statusSpan.innerHTML = ''; return; }
      handleJobOutcome(resumed);
      setBusy(fullButton, false);
    }

    async function startRun(extra, busyEl) {
      if (!currentEpisodeId) { toast('Wybierz odcinek Rolki w pickerze u góry.', 'warn'); return; }
      const el = busyEl || fullButton;
      setBusy(el, true, 'W toku…');
      statusSpan.innerHTML = statusTag('running');
      try {
        const params = {
          candidate_id: candidateSelect.value || undefined,
          no_resume: document.getElementById('r7-noresume').checked || undefined,
          ...extra,
        };
        const job = await Api.reelsRunR7(currentEpisodeId, params);
        const finished = job.status !== 'running'
          ? job
          : await pollJobUntilDone(job.job_id, (j) => {
              statusSpan.innerHTML = statusTag(j.status);
              updateLogBox(log, j);
            });
        handleJobOutcome(finished);
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(el, false);
      }
    }

    loadTextSections();
    refreshCandidateSelect();
    renderList();
    attachToRunningR7();

    document.getElementById('r7-refresh').addEventListener('click', async () => {
      await refreshCandidateSelect();
      await renderList();
    });
    fullButton.addEventListener('click', () => startRun({}));
    document.getElementById('r7-run-scenes').addEventListener('click', (e) =>
      startRun({ scenes_only: true }, e.target));
  }

  registerPanel('r7', {
    onShow: (podcastId) => { currentEpisodeId = podcastId || null; render(); },
    onPodcastChange: (podcastId) => {
      currentEpisodeId = podcastId || null;
      if (container.classList.contains('panel--active')) render();
    },
  });
})();
