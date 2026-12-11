(function () {
  const container = document.getElementById('panel-a6');
  let currentEpisodeId = null;
  let catalog = null;

  function render() {
    container.innerHTML = '';

    const modelCard = makeCard('Model generujący');
    modelCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Kliknij "Zapisz", żeby wybór obowiązywał dla tego odcinka — '
        + 'także przy "Generuj całość". Bez zapisu backend bierze wartości z configu '
        + '(api_video_generate.provider / .model). "✕" kasuje zapis i wraca do configu.',
    }));
    const modelRow = document.createElement('div');
    modelRow.className = 'btn-row';
    modelRow.innerHTML = `
      <label>dostawca <select id="a6-provider"></select></label>
      <label>model <select id="a6-model" style="min-width:340px;"></select></label>
      <button class="btn btn--icon" id="a6-model-save" title="Zapisz na stałe dla tego odcinka">💾 Zapisz</button>
      <button class="btn btn--icon" id="a6-model-clear" title="Usuń zapis — wróć do wartości z configu">✕</button>
      <span id="a6-model-status"></span>`;
    modelCard.appendChild(modelRow);
    const modelInfo = document.createElement('div');
    modelInfo.className = 'field-hint';
    modelInfo.id = 'a6-model-info';
    modelCard.appendChild(modelInfo);
    container.appendChild(modelCard);

    const promptCard = makeCard('Zbuduj prompty (A5)');
    promptCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Skleja opis wizualny z A1 + dosłowny tekst narracji + ambient '
        + '+ instrukcję napisów. Bloki poza opisem wizualnym są w configu '
        + '(api_video_prompt) — tam się je stroi. Uruchom przed A6.',
    }));
    const promptRow = document.createElement('div');
    promptRow.className = 'btn-row';
    promptRow.innerHTML = `
      <button class="btn" id="a5-run">Zbuduj prompty (A5)</button>
      <span id="a5-status"></span>`;
    promptCard.appendChild(promptRow);
    const promptLog = makeLogBox('a5-log');
    promptCard.appendChild(promptLog);
    container.appendChild(promptCard);

    const runCard = makeCard('Uruchom A6 (generacja przez API)');
    runCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Wymaga A5 (prompty). Każda scena = jedno wywołanie API. '
        + 'Rozliczenie per sekunda wygenerowanego wideo — długość sceny jest '
        + 'zaokrąglana w górę (fal: do pełnej sekundy, Google: do 4/6/8s).',
    }));
    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <select id="a6-candidate"><option value="">wszyscy zatwierdzeni</option></select>
      <button class="btn btn--primary" id="a6-run">Run A6</button>
      <button class="btn btn--icon" id="a6-refresh" title="Odśwież">⟳</button>
      <label>max scen <input type="number" id="a6-max" style="width:70px;" placeholder="bez limitu"></label>
      <label><input type="checkbox" id="a6-noresume"> nadpisz istniejące</label>
      <span id="a6-status"></span>`;
    runCard.appendChild(runRow);
    const log = makeLogBox('a6-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const listHeader = makeCard('Sceny');
    container.appendChild(listHeader);
    const list = document.createElement('div');
    list.id = 'a6-list';
    container.appendChild(list);

    const candidateSelect = document.getElementById('a6-candidate');
    const runButton = document.getElementById('a6-run');
    const statusSpan = document.getElementById('a6-status');
    const a5Button = document.getElementById('a5-run');
    const a5Status = document.getElementById('a5-status');
    const providerSel = document.getElementById('a6-provider');
    const modelSel = document.getElementById('a6-model');

    async function loadCatalog() {
      try {
        catalog = catalog || await Api.apiVideoModels();
      } catch (err) {
        modelInfo.textContent = 'Nie udało się pobrać katalogu modeli: ' + err.message;
        return;
      }
      providerSel.innerHTML = (catalog.providers || [])
        .map((p) => `<option value="${p}">${p}</option>`).join('');
      modelSel.innerHTML = (catalog.fal_models || [])
        .map((m) => `<option value="${m.id}">${m.label}</option>`).join('');
      updateModelInfo();
      await loadSavedModel();
    }

    function updateModelInfo() {
      const m = (catalog?.fal_models || []).find((x) => x.id === modelSel.value);
      if (!m) { modelInfo.textContent = ''; return; }
      modelInfo.textContent = m.native_audio
        ? `${m.id} — NATYWNE AUDIO (dialog i dźwięki generowane razem z obrazem)`
        : `${m.id} — BEZ AUDIO (sam obraz; ten tryb zakłada audio z modelu, `
          + `więc taki model da niemy klip)`;
    }

    modelSel.addEventListener('change', updateModelInfo);

    async function loadSavedModel() {
      if (!currentEpisodeId) return;
      try {
        const saved = await Api.apiVideoModelSettingsGet(currentEpisodeId);
        if (saved.provider) providerSel.value = saved.provider;
        if (saved.model) modelSel.value = saved.model;
        const st = document.getElementById('a6-model-status');
        st.textContent = (saved.provider || saved.model) ? '● zapisany dla odcinka' : '';
        updateModelInfo();
      } catch (_) {  }
    }

    document.getElementById('a6-model-save').addEventListener('click', async () => {
      if (!currentEpisodeId) { toast('Wybierz odcinek w pickerze u góry.', 'warn'); return; }
      const st = document.getElementById('a6-model-status');
      try {
        await Api.apiVideoModelSettingsSet(currentEpisodeId,
          providerSel.value, modelSel.value);
        st.textContent = '✓ zapisano dla odcinka';
      } catch (err) {
        toastError(err);
      }
    });

    document.getElementById('a6-model-clear').addEventListener('click', async () => {
      if (!currentEpisodeId) { toast('Wybierz odcinek w pickerze u góry.', 'warn'); return; }
      const st = document.getElementById('a6-model-status');
      try {
        await Api.apiVideoModelSettingsSet(currentEpisodeId, null, null);
        st.textContent = '✓ usunięto zapis — wraca config';
        setTimeout(() => { st.textContent = ''; }, 4000);
      } catch (err) {
        toastError(err);
      }
    });

    async function refreshCandidateSelect() {
      const previous = candidateSelect.value;
      candidateSelect.innerHTML = '<option value="">wszyscy zatwierdzeni</option>';
      if (!currentEpisodeId) return;
      try {
        const data = await Api.apiVideoCandidates(currentEpisodeId);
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
        list.innerHTML = '<div class="panel-empty">Wybierz odcinek w pickerze u góry.</div>';
        return;
      }
      let data;
      try {
        data = await Api.apiVideoCandidates(currentEpisodeId);
      } catch (err) {
        list.innerHTML = `<div class="panel-empty">${escapeHtml(err.message)}</div>`;
        return;
      }
      const cands = (data.candidates || []).filter((c) => (c.scenes || []).length);
      if (!cands.length) {
        list.innerHTML = '<div class="panel-empty">Brak scen — uruchom A1.</div>';
        return;
      }
      for (const cand of cands) {
        const card = makeCard(`${cand.id} — ${cand.title}`);
        for (const scene of (cand.scenes || [])) {
          const row = document.createElement('div');
          row.className = 'field';
          const hasPrompt = !!scene.video_prompt;
          const video = `<video controls preload="none" style="display:block;margin:4px 0;max-width:200px;border-radius:6px;"
                  src="${Api.apiVideoClipUrl(currentEpisodeId, cand.id, scene.id)}"></video>`;
          row.innerHTML = `
            <label>${escapeHtml(scene.id)}
              <span class="tag">${escapeHtml(String(scene.duration_s || '?'))}s</span>
              <span class="tag">${hasPrompt ? 'prompt ✓' : 'brak promptu'}</span></label>
            ${video}
            <div class="btn-row">
              <button class="btn" data-cand="${escapeHtml(cand.id)}"
                      data-scene="${escapeHtml(scene.id)}">Regeneruj scenę</button>
            </div>`;
          card.appendChild(row);
        }
        card.addEventListener('click', async (e) => {
          const btn = e.target.closest('button[data-scene]');
          if (!btn) return;
          await startRun({ candidate_id: btn.dataset.cand,
                           only_scene: btn.dataset.scene, no_resume: true }, btn);
        });
        list.appendChild(card);
      }
    }

    function runParams(extra) {
      const v = document.getElementById('a6-max').value.trim();
      return {
        candidate_id: candidateSelect.value || undefined,
        max_scenes: v === '' ? undefined : Number(v),
        no_resume: document.getElementById('a6-noresume').checked || undefined,
        ...extra,
      };
    }

    async function startRun(extra, busyEl) {
      if (!currentEpisodeId) { toast('Wybierz odcinek w pickerze u góry.', 'warn'); return; }
      const el = busyEl || runButton;
      setBusy(el, true, 'W toku…');
      statusSpan.innerHTML = statusTag('running');
      try {
        const job = await Api.apiVideoRunA6(currentEpisodeId, runParams(extra));
        const finished = job.status !== 'running' ? job
          : await pollJobUntilDone(job.job_id, (j) => {
              statusSpan.innerHTML = statusTag(j.status);
              updateLogBox(log, j);
            });
        if (finished.status === 'done') {
          toast('A6 zakończone — sceny gotowe.', 'ok');
          renderList();
        } else {
          toastError(new Error(finished.error || 'A6 zakończone błędem — sprawdź log.'));
        }
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(el, false);
      }
    }

    a5Button.addEventListener('click', async () => {
      if (!currentEpisodeId) { toast('Wybierz odcinek w pickerze u góry.', 'warn'); return; }
      setBusy(a5Button, true, 'W toku…');
      a5Status.innerHTML = statusTag('running');
      try {
        const job = await Api.apiVideoRunA5(currentEpisodeId, {
          candidate_id: candidateSelect.value || undefined });
        const finished = job.status !== 'running' ? job
          : await pollJobUntilDone(job.job_id, (j) => {
              a5Status.innerHTML = statusTag(j.status);
              updateLogBox(promptLog, j);
            });
        if (finished.status === 'done') {
          toast('A5 zakończone — prompty gotowe.', 'ok');
          renderList();
        } else {
          toastError(new Error(finished.error || 'A5 zakończone błędem.'));
        }
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(a5Button, false);
      }
    });

    runButton.addEventListener('click', () => startRun({}));
    document.getElementById('a6-refresh').addEventListener('click', async () => {
      await refreshCandidateSelect();
      await renderList();
    });

    loadCatalog();
    refreshCandidateSelect();
    renderList();
  }

  registerPanel('a6', {
    onShow: (podcastId) => { currentEpisodeId = podcastId || null; render(); },
    onPodcastChange: (podcastId) => {
      currentEpisodeId = podcastId || null;
      if (container.classList.contains('panel--active')) render();
    },
  });
})();
