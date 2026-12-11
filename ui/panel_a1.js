(function () {
  const container = document.getElementById('panel-a1');

  let currentEpisodeId = null;
  let culturesCache = null;

  function riskTag(level) {
    const map = { low: 'ok', medium: 'warn', high: 'error' };
    return `<span class="tag tag--${map[level] || 'warn'}">risk: ${escapeHtml(level || '?')}</span>`;
  }

  function statusLabel(status) {
    const map = { candidate: 'kandydat', approved: 'zatwierdzony', rejected: 'odrzucony' };
    const cls = { candidate: 'warn', approved: 'ok', rejected: 'error' };
    return `<span class="tag tag--${cls[status] || 'warn'}">${escapeHtml(map[status] || status)}</span>`;
  }


  async function renderCandidates(listEl) {
    listEl.innerHTML = '';
    if (!currentEpisodeId) {
      listEl.innerHTML = '<div class="panel-empty">Wybierz odcinek Rolki w pickerze u góry.</div>';
      return;
    }
    let data;
    try {
      data = await Api.apiVideoCandidates(currentEpisodeId);
    } catch (err) {
      listEl.innerHTML = `<div class="panel-empty">${escapeHtml(err.message)}</div>`;
      return;
    }
    const candidates = data.candidates || [];
    if (!candidates.length) {
      listEl.innerHTML = '<div class="panel-empty">R1 nie zwróciło kandydatów.</div>';
      return;
    }
    for (const cand of candidates) {
      const card = makeCard(`${cand.id} — ${cand.title}`);

      const meta = document.createElement('div');
      meta.className = 'field-hint';
      meta.innerHTML = `${statusLabel(cand.production_status)} ${riskTag(cand.moderation_risk && cand.moderation_risk.level)}`
        + (cand.moderation_risk && cand.moderation_risk.reason
          ? ` — ${escapeHtml(cand.moderation_risk.reason)}` : '');
      card.appendChild(meta);

      const thought = document.createElement('p');
      thought.innerHTML = `<strong>Myśl rolki:</strong> ${escapeHtml(cand.core_thought || '')}`;
      card.appendChild(thought);

      const hooksWrap = document.createElement('div');
      hooksWrap.className = 'field';
      hooksWrap.innerHTML = '<label>Hook (wybierz wariant):</label>';
      (cand.hook_variants || []).forEach((h, idx) => {
        const row = document.createElement('div');
        row.className = 'checkbox-row';
        const checked = cand.selected_hook_index === idx ? 'checked' : '';
        const inputId = `r1-hook-${cand.id}-${idx}`;
        row.innerHTML = `
          <input type="radio" name="r1-hook-${escapeHtml(cand.id)}" id="${inputId}"
                 value="${idx}" ${checked}>
          <label for="${inputId}">
            <strong>${escapeHtml(h.card)}</strong>
            <span class="field-hint">${escapeHtml(h.spoken)}</span>
          </label>`;
        row.querySelector('input').addEventListener('change', async () => {
          try {
            await Api.apiVideoSelectCandidate(currentEpisodeId, cand.id, { hook_index: idx });
            cand.selected_hook_index = idx;
            toast(`Hook ${idx + 1} zapisany dla ${cand.id}.`, 'ok');
          } catch (err) { toastError(err); }
        });
        hooksWrap.appendChild(row);
      });
      card.appendChild(hooksWrap);

      const scenes = document.createElement('details');
      const sceneItems = (cand.scenes || []).map(s => (
        `<li><strong>${escapeHtml(s.id)}</strong> [${escapeHtml(s.scene_intent)}] `
        + `${escapeHtml(s.narration_text_en)}<br>`
        + `<span class="field-hint">${escapeHtml(s.visual_seed)}</span></li>`
      )).join('');
      scenes.innerHTML = `<summary>Sceny (${(cand.scenes || []).length}) + CTA</summary>`
        + `<ol>${sceneItems}</ol>`
        + `<p><strong>CTA:</strong> ${escapeHtml(cand.cta && cand.cta.card || '')} — `
        + `<span class="field-hint">${escapeHtml(cand.cta && cand.cta.spoken || '')}</span></p>`;
      card.appendChild(scenes);

      const claims = document.createElement('details');
      const claimItems = (cand.source_claims || []).map(c => (
        `<li>${escapeHtml(c.claim)} <span class="field-hint">(${escapeHtml(c.source_section)})</span></li>`
      )).join('');
      claims.innerHTML = `<summary>Source claims (${(cand.source_claims || []).length})</summary><ul>${claimItems}</ul>`;
      card.appendChild(claims);

      const btnRow = document.createElement('div');
      btnRow.className = 'btn-row';
      btnRow.innerHTML = `
        <button class="btn btn--primary" data-act="approved">Zatwierdź do produkcji</button>
        <button class="btn" data-act="rejected">Odrzuć</button>`;
      btnRow.addEventListener('click', async (e) => {
        const btn = e.target.closest('button[data-act]');
        if (!btn) return;
        if (btn.dataset.act === 'approved' && (cand.selected_hook_index === null || cand.selected_hook_index === undefined)) {
          toast('Najpierw wybierz wariant hooka.', 'warn');
          return;
        }
        setBusy(btn, true, 'Zapis…');
        try {
          await Api.apiVideoSelectCandidate(currentEpisodeId, cand.id, { production_status: btn.dataset.act });
          toast(`${cand.id}: ${btn.dataset.act === 'approved' ? 'zatwierdzony' : 'odrzucony'}.`, 'ok');
          await renderCandidates(listEl);
        } catch (err) {
          toastError(err);
        } finally {
          setBusy(btn, false);
        }
      });
      card.appendChild(btnRow);

      listEl.appendChild(card);
    }
  }


  async function ensureCultures() {
    if (!culturesCache) {
      culturesCache = await Api.apiVideoCultures();
    }
    return culturesCache;
  }

  function render() {
    container.innerHTML = '';
    buildWanAudioClearCard(container, 'A1', () => currentEpisodeId, { idPrefix: 'clr-a1' });

    const ingestCard = makeCard('Nowy odcinek Rolki (źródło + kultura + CTA)');
    ingestCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Wgraj artykuł ze strony (.docx/.md/.txt), wybierz kulturę (steruje '
        + 'słownictwem i stylem wizualnym R1/R2), podaj tytuł roboczy i URL artykułu '
        + 'na example.co.uk — URL trafi do CTA każdej rolki z tego źródła. '
        + 'Jeden dokument = seria 4-8 kandydatów na rolki.',
    }));
    const grid = renderFieldGrid([
      { key: 'title', label: 'Tytuł roboczy odcinka', type: 'text', value: '' },
      { key: 'url', label: 'URL artykułu (CTA)', type: 'text', value: 'https://example.co.uk/' },
    ]);
    ingestCard.appendChild(grid);
    const cultureField = document.createElement('div');
    cultureField.className = 'field';
    cultureField.innerHTML = `
      <label for="r1-culture">Kultura</label>
      <select id="r1-culture"><option value="">— wczytywanie —</option></select>`;
    ingestCard.appendChild(cultureField);
    const fileField = document.createElement('div');
    fileField.className = 'field';
    fileField.innerHTML = `
      <label for="r1-file">Plik źródłowy</label>
      <input type="file" id="r1-file" accept=".docx,.md,.txt">`;
    ingestCard.appendChild(fileField);
    const ingestRow = document.createElement('div');
    ingestRow.className = 'btn-row';
    ingestRow.innerHTML = '<button class="btn btn--primary" id="r1-ingest">Utwórz odcinek</button>';
    ingestCard.appendChild(ingestRow);
    container.appendChild(ingestCard);

    buildApiVideoRunAllCard(container, () => currentEpisodeId, { idPrefix: 'a1-all' });

    const runCard = makeCard('R1 — Analiza (hook + kandydaci na rolki)');
    const runGrid = renderFieldGrid([
      { key: 'min', label: 'Min. kandydatów', type: 'number', value: 4, step: 1 },
      { key: 'max', label: 'Maks. kandydatów', type: 'number', value: 8, step: 1 },
    ]);
    runCard.appendChild(runGrid);
    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <button class="btn btn--primary" id="r1-run">Run R1</button>
      <span id="r1-run-status"></span>`;
    runCard.appendChild(runRow);
    const log = makeLogBox('r1-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const candHeader = makeCard('Kandydaci na rolki');
    candHeader.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: 'Wybór hooka i decyzja zatwierdź/odrzuć należą do Ciebie — R1 tylko '
        + 'proponuje. Zatwierdzenie wymaga wybranego hooka.',
    }));
    container.appendChild(candHeader);
    const candList = document.createElement('div');
    candList.id = 'r1-candidates';
    container.appendChild(candList);

    const runButton = document.getElementById('r1-run');
    const statusSpan = document.getElementById('r1-run-status');
    const cultureSelect = document.getElementById('r1-culture');

    ensureCultures().then(cultures => {
      cultureSelect.innerHTML = cultures.map(c =>
        `<option value="${escapeHtml(c.id)}">${escapeHtml(c.label)}</option>`).join('');
    }).catch(toastError);

    renderCandidates(candList);
    attachToRunningR1();

    document.getElementById('r1-ingest').addEventListener('click', async (e) => {
      const button = e.target;
      const values = readFieldGrid(grid);
      const fileInput = document.getElementById('r1-file');
      const file = fileInput.files && fileInput.files[0];
      if (!file) { toast('Wybierz plik źródłowy.', 'warn'); return; }
      if (!cultureSelect.value) { toast('Wybierz kulturę.', 'warn'); return; }
      const fd = new FormData();
      fd.append('file', file);
      fd.append('title', values.title || '');
      fd.append('article_url', values.url || '');
      fd.append('culture', cultureSelect.value);
      setBusy(button, true, 'Tworzenie…');
      try {
        const result = await Api.apiVideoIngest(fd);
        toast(`Utworzono odcinek: ${result.episode_id}`, 'ok');
        await selectNewPodcast(result.episode_id);
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });

    function handleJobOutcome(job) {
      if (job.status === 'done') {
        toast('R1 zakończone — kandydaci gotowi.', 'ok');
        renderCandidates(candList);
      } else {
        toastError(new Error(job.error || 'R1 zakończone błędem — sprawdź log subprocesu.'));
      }
    }

    async function attachToRunningR1() {
      if (!currentEpisodeId) return;
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('R1', currentEpisodeId, (j) => {
        statusSpan.innerHTML = statusTag(j.status);
        updateLogBox(log, j);
      });
      if (resumed === null) { setBusy(runButton, false); statusSpan.innerHTML = ''; return; }
      handleJobOutcome(resumed);
      setBusy(runButton, false);
    }

    runButton.addEventListener('click', async (e) => {
      const button = e.target;
      if (!currentEpisodeId) { toast('Wybierz odcinek Rolki w pickerze u góry.', 'warn'); return; }
      const runValues = readFieldGrid(runGrid);
      setBusy(button, true, 'W toku…');
      statusSpan.innerHTML = statusTag('running');
      try {
        const job = await Api.apiVideoRunA1(currentEpisodeId, {
          min_candidates: runValues.min, max_candidates: runValues.max,
        });
        statusSpan.innerHTML = statusTag(job.status);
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
        setBusy(button, false);
      }
    });
  }

  registerPanel('a1', {
    onShow: (podcastId) => { currentEpisodeId = podcastId || null; render(); },
    onPodcastChange: (podcastId) => {
      currentEpisodeId = podcastId || null;
      if (container.classList.contains('panel--active')) render();
    },
  });
})();
