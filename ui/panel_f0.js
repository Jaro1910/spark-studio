(function () {
  const container = document.getElementById('panel-f0');

  async function render() {
    container.innerHTML = '';

    const card = makeCard('Nowy odcinek');
    const form = document.createElement('div');

    let languages = [];
    let extensions = [];
    let cultures = [];
    try {
      [languages, extensions, cultures] = await Promise.all([
        Api.ingestLanguages(),
        Api.ingestExtensions(),
        Api.ingestCultures(),
      ]);
    } catch (err) {
      toastError(err);
    }

    form.innerHTML = `
      <div class="field-grid">
        <div class="field">
          <label for="f0-title">Tytuł</label>
          <input type="text" id="f0-title" placeholder="np. Słowianie przed chrztem">
        </div>
        <div class="field">
          <label for="f0-source-lang">Język źródłowy</label>
          <select id="f0-source-lang">
            ${languages.map(l => `<option value="${escapeHtml(l)}">${escapeHtml(l)}</option>`).join('')}
          </select>
        </div>
        <div class="field">
          <label for="f0-target-lang">Język docelowy (dialog/TTS)</label>
          <select id="f0-target-lang">
            ${languages.map(l => `<option value="${escapeHtml(l)}" ${l === 'pl' ? 'selected' : ''}>${escapeHtml(l)}</option>`).join('')}
          </select>
        </div>
        <div class="field">
          <label for="f0-culture">Kultura odcinka</label>
          <select id="f0-culture">
            ${cultures.map(c => `<option value="${escapeHtml(c.id)}" ${c.id === 'slavic' ? 'selected' : ''}>${escapeHtml(c.label)}</option>`).join('')}
          </select>
          <span class="field-hint">Kieruje prompty wszystkich faz (narracja, obrazy, ruch) na wybraną kulturę — biom, epoka, technologia.</span>
        </div>
      </div>

      <div class="field" style="margin-top:14px;">
        <label>Źródło tekstu</label>
        <div class="checkbox-row">
          <input type="radio" name="f0-source-kind" id="f0-kind-file" value="file" checked>
          <label for="f0-kind-file" style="text-transform:none; font-size:13px;">Plik (${extensions.join(', ')})</label>
          <input type="radio" name="f0-source-kind" id="f0-kind-text" value="text" style="margin-left:16px;">
          <label for="f0-kind-text" style="text-transform:none; font-size:13px;">Wklejony tekst</label>
        </div>
      </div>

      <div class="field" id="f0-file-row" style="margin-top:8px;">
        <label for="f0-file">Plik</label>
        <input type="file" id="f0-file" accept="${extensions.join(',')}">
      </div>

      <div class="field" id="f0-text-row" style="margin-top:8px; display:none;">
        <label for="f0-text">Tekst do przetworzenia</label>
        <textarea id="f0-text" style="min-height:220px;" placeholder="Wklej tutaj treść artykułu/eseju..."></textarea>
        <span class="field-hint">Zostanie wysłane jako plik .txt — bez różnicy względem uploadu pliku tekstowego.</span>
      </div>

      <div class="btn-row">
        <button class="btn btn--primary" id="f0-submit">Utwórz odcinek</button>
        <button class="btn btn--primary" id="f0-submit-full">Uruchom cały cykl (wybrany odcinek)</button>
      </div>
      <div class="field">
        <span class="field-hint">Przepływ pracy: 1) "Utwórz odcinek" — tworzy i zaznacza odcinek w topbarze; 2) zapisz ustawienia odcinka w panelach faz (nadpisania trafiają do config_override.yaml); 3) "Uruchom cały cykl" — odpala pełny pipeline dla odcinka WYBRANEGO w topbarze, z jego zapisanymi ustawieniami.</span>
      </div>
    `;
    card.appendChild(form);
    container.appendChild(card);

    const progressCard = makeCard('Postęp pełnego przebiegu');
    progressCard.style.display = 'none';
    const progressStatus = document.createElement('div');
    progressStatus.id = 'f0-full-status';
    progressStatus.style.marginBottom = '8px';
    progressCard.appendChild(progressStatus);
    const progressList = document.createElement('div');
    progressList.className = 'file-list';
    progressCard.appendChild(progressList);
    container.appendChild(progressCard);

    function renderFullProgress(rangeJob) {
      if (!rangeJob) { progressList.innerHTML = ''; return; }
      progressList.innerHTML = rangeJob.phases.map(phase => {
        const pj = rangeJob.phase_jobs.find(j => j.phase === phase);
        let tag;
        if (pj) {
          tag = statusTag(pj.status);
        } else if (phase === rangeJob.current_phase) {
          tag = statusTag('running');
        } else {
          tag = '<span class="tag">w kolejce</span>';
        }
        return `
          <div class="file-row">
            <span class="file-row__name mono">${escapeHtml(phase)}</span>
            <span class="file-row__meta">${tag}</span>
          </div>`;
      }).join('');
    }

    const fileRow = document.getElementById('f0-file-row');
    const textRow = document.getElementById('f0-text-row');
    for (const radio of document.getElementsByName('f0-source-kind')) {
      radio.addEventListener('change', (e) => {
        const isText = e.target.value === 'text';
        fileRow.style.display = isText ? 'none' : '';
        textRow.style.display = isText ? '' : 'none';
      });
    }

    function buildIngestRequest() {
      const title = document.getElementById('f0-title').value.trim();
      const sourceLang = document.getElementById('f0-source-lang').value;
      const targetLang = document.getElementById('f0-target-lang').value;
      const culture = document.getElementById('f0-culture').value;
      const kind = document.querySelector('input[name="f0-source-kind"]:checked').value;

      if (!title) { toast('Podaj tytuł odcinka.', 'error'); return null; }

      let file;
      if (kind === 'text') {
        const text = document.getElementById('f0-text').value.trim();
        if (!text) { toast('Wklej treść tekstu do przetworzenia.', 'error'); return null; }
        file = new File([text], 'wklejony_tekst.txt', { type: 'text/plain' });
      } else {
        file = document.getElementById('f0-file').files[0];
        if (!file) { toast('Wybierz plik wejściowy.', 'error'); return null; }
      }

      const formData = new FormData();
      formData.append('file', file);
      const url = `/ingest?${new URLSearchParams({
        title, source_language: sourceLang, language: targetLang, culture,
      }).toString()}`;
      return { url, formData };
    }

    document.getElementById('f0-submit').addEventListener('click', async (e) => {
      const button = e.target;
      const req = buildIngestRequest();
      if (!req) return;

      setBusy(button, true, 'Tworzę…');
      try {
        const result = await apiFetch(req.url, { method: 'POST', isFormData: true, body: req.formData });
        toast(`Utworzono odcinek: ${result.podcast_id}`, 'ok');
        await selectNewPodcast(result.podcast_id);
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });

    document.getElementById('f0-submit-full').addEventListener('click', async (e) => {
      const button = e.target;

      const podcastId = getCurrentPodcastId();
      if (!podcastId) {
        toast('Najpierw wybierz odcinek w topbarze (albo utwórz nowy przyciskiem "Utwórz odcinek").', 'error');
        return;
      }

      const mode = getCurrentPipelineMode();
      let phases;
      try {
        phases = await Api.phases(mode);
      } catch (err) {
        toastError(err);
        setBusy(button, false);
        return;
      }
      const runnablePhases = phases.filter(p => p !== 'F0');
      const fromPhase = runnablePhases[0];
      const toPhase = runnablePhases[runnablePhases.length - 1];

      const statusSpan = document.getElementById('f0-full-status');
      progressCard.style.display = '';
      statusSpan.innerHTML = statusTag('running');
      renderFullProgress({ phases: runnablePhases, phase_jobs: [], current_phase: fromPhase });

      setBusy(button, true, `Pipeline: ${fromPhase} → ${toPhase}…`);
      try {
        const rangeJob = await runRangeAndPoll(podcastId, fromPhase, toPhase, (rj) => {
          statusSpan.innerHTML = statusTag(rj.status);
          renderFullProgress(rj);
        });
        if (rangeJob.status === 'done') {
          toast(`Pipeline zakończony — odcinek ${podcastId} gotowy.`, 'ok');
        } else {
          toastError(new Error(rangeJob.error || 'Pipeline zakończony błędem — sprawdź zakładkę Joby.'));
        }
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });
  }

  registerPanel('f0', {
    onShow: () => render(),
  });
})();