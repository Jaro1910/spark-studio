(function () {
  const container = document.getElementById('panel-f3');

  async function render(podcastId) {
    container.innerHTML = '';

    let voices;
    try {
      voices = await Api.voices();
    } catch (err) {
      toastError(err);
      return;
    }

    const voicesCard = makeCard('Próbki głosu do klonowania (globalne, src/voices/)');
    const voicesHint = document.createElement('div');
    voicesHint.className = 'field-hint';
    voicesHint.style.marginBottom = '8px';
    voicesHint.textContent = 'Współdzielone między WSZYSTKIMI odcinkami — to nie jest ustawienie per-podcast.';
    voicesCard.appendChild(voicesHint);

    const voicesList = document.createElement('div');
    voicesList.className = 'file-list';
    function renderVoicesList() {
      voicesList.innerHTML = voices.length ? voices.map(v => `
        <div class="file-row">
          <span class="file-row__name">${escapeHtml(v.filename)}</span>
          <span class="file-row__meta">${formatBytes(v.size_bytes)}
            <button class="btn btn--icon" data-delete-voice="${escapeHtml(v.filename)}" title="Usuń">✕</button>
          </span>
        </div>
      `).join('') : '<div class="field-hint">Brak próbek — wgraj plik poniżej.</div>';
    }
    renderVoicesList();
    voicesCard.appendChild(voicesList);

    const uploadRow = document.createElement('div');
    uploadRow.className = 'btn-row';
    uploadRow.innerHTML = `
      <input type="file" id="f3-voice-file" accept=".wav,.mp3,.flac,.m4a">
      <button class="btn btn--primary" id="f3-voice-upload">Wgraj próbkę</button>
    `;
    voicesCard.appendChild(uploadRow);
    container.appendChild(voicesCard);

    voicesList.addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-delete-voice]');
      if (!btn) return;
      const filename = btn.dataset.deleteVoice;
      if (!confirm(`Usunąć próbkę "${filename}"? Jeśli jest używana w config_override jakiegoś odcinka, ten odcinek przestanie działać przy następnym F3.`)) return;
      try {
        await Api.deleteVoice(filename);
        voices = voices.filter(v => v.filename !== filename);
        renderVoicesList();
        toast(`Usunięto ${filename}.`, 'ok');
      } catch (err) {
        toastError(err);
      }
    });

    document.getElementById('f3-voice-upload').addEventListener('click', async (e) => {
      const button = e.target;
      const fileInput = document.getElementById('f3-voice-file');
      const file = fileInput.files[0];
      if (!file) { toast('Wybierz plik audio.', 'error'); return; }
      const formData = new FormData();
      formData.append('file', file);
      setBusy(button, true, 'Wgrywam…');
      try {
        const sample = await Api.uploadVoice(formData);
        voices.push(sample);
        renderVoicesList();
        fileInput.value = '';
        toast(`Wgrano ${sample.filename}.`, 'ok');
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });

    const assignCard = makeCard(podcastId ? `Przypisanie głosów — odcinek ${podcastId}` : 'Przypisanie głosów');
    if (!podcastId) {
      assignCard.appendChild(Object.assign(document.createElement('div'), {
        className: 'panel-empty', textContent: 'Wybierz odcinek w górnym pasku, aby przypisać głosy A/B.',
      }));
      container.appendChild(assignCard);
      return;
    }

    let override;
    try {
      override = await Api.configGet(podcastId);
    } catch (err) {
      toastError(err);
      return;
    }
    const voicesOverride = (override.tts && override.tts.voices) || {};
    const useLlmTone = override.tts && override.tts.use_llm_tone !== undefined
      ? override.tts.use_llm_tone : true;
    const voiceFileOptions = ['', ...voices.map(v => v.filename)];

    function speakerFields(speakerKey, current) {
      const cfg = typeof current === 'object' && current !== null ? current : { name: current || '', wav: '', tone: '' };
      return [
        { key: `${speakerKey}_name`, label: `Speaker ${speakerKey} — opis głosu`, type: 'text',
          value: cfg.name || '', hint: 'Po angielsku, np. „a middle-aged man, deep calm voice”. VoxCPM2 sam tworzy głos z opisu i trzyma go w kolejnych wypowiedziach.' },
        { key: `${speakerKey}_wav`, label: `Speaker ${speakerKey} — klon próbki (priorytet nad opisem)`, type: 'select',
          value: cfg.wav || '', options: voiceFileOptions },
        { key: `${speakerKey}_tone`, label: `Speaker ${speakerKey} — ton (opcjonalnie)`, type: 'text', value: cfg.tone || '',
          hint: 'Puste = użyj globalnego tts.tone. Ignorowane per-turę, jeśli automatyczny ton z LLM jest włączony.' },
      ];
    }

    const toneToggleGrid = renderFieldGrid([
      { key: 'use_llm_tone', label: 'Automatyczny ton z LLM (per wypowiedź)', type: 'checkbox',
        value: useLlmTone,
        hint: 'F1 ocenia charakter/emocję każdej wypowiedzi i wybiera ton (spokojny/ciepły/dramatyczny/szeptany/autorytatywny/energiczny). Odznacz, żeby wrócić do jednego, stałego tonu dla całego odcinka (z pól "ton" poniżej albo globalnego tts.tone) — np. gdy automatyczny wybór wypada niesatysfakcjonująco.' },
    ]);
    assignCard.appendChild(toneToggleGrid);

    const assignGrid = renderFieldGrid([
      ...speakerFields('A', voicesOverride.A),
      ...speakerFields('B', voicesOverride.B),
    ]);
    assignCard.appendChild(assignGrid);

    const assignSaveRow = document.createElement('div');
    assignSaveRow.className = 'btn-row';
    assignSaveRow.innerHTML = `<button class="btn btn--primary" id="f3-assign-save">Zapisz przypisanie</button>`;
    assignCard.appendChild(assignSaveRow);
    container.appendChild(assignCard);

    document.getElementById('f3-assign-save').addEventListener('click', async (e) => {
      const button = e.target;
      const toneToggleValues = readFieldGrid(toneToggleGrid);
      const values = readFieldGrid(assignGrid);
      const buildSpeakerCfg = (key) => {
        const out = {};
        if (values[`${key}_name`]) out.name = values[`${key}_name`];
        if (values[`${key}_wav`]) out.wav = `src/voices/${values[`${key}_wav`]}`;
        if (values[`${key}_tone`]) out.tone = values[`${key}_tone`];
        if (Object.keys(out).length === 1 && out.name) return out.name;
        return out;
      };
      const payload = {
        tts: {
          ...(override.tts || {}),
          use_llm_tone: toneToggleValues.use_llm_tone,
          voices: { A: buildSpeakerCfg('A'), B: buildSpeakerCfg('B') },
        },
      };
      setBusy(button, true, 'Zapisuję…');
      try {
        await Api.configSet(podcastId, { ...override, ...payload });
        toast('Zapisano przypisanie głosów dla tego odcinka.', 'ok');
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });

    const runCard = makeCard('Uruchom F3');
    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <button class="btn btn--primary" id="f3-run">Run F3</button>
      <span id="f3-run-status"></span>
    `;
    runCard.appendChild(runRow);
    const log = makeLogBox('f3-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    const runButton = document.getElementById('f3-run');
    const statusSpan = document.getElementById('f3-run-status');

    function handleJobOutcome(job) {
      if (job.status === 'done') toast('F3 zakończone.', 'ok');
      else toastError(new Error(job.error || 'F3 zakończone błędem — sprawdź log subprocesu.'));
    }

    (async () => {
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('F3', podcastId, (j) => {
        statusSpan.innerHTML = statusTag(j.status);
        updateLogBox(log, j);
      });
      if (resumed === null) { setBusy(runButton, false); return; }
      handleJobOutcome(resumed);
      setBusy(runButton, false);
    })();

    runButton.addEventListener('click', async (e) => {
      const button = e.target;
      setBusy(button, true, 'W toku…');
      statusSpan.innerHTML = statusTag('running');
      try {
        const job = await runPhaseAndPoll('F3', podcastId, {}, (j) => {
          statusSpan.innerHTML = statusTag(j.status);
          updateLogBox(log, j);
        });
        handleJobOutcome(job);
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });
  }

  registerPanel('f3', {
    onShow: (podcastId) => render(podcastId),
    onPodcastChange: (podcastId) => render(podcastId),
  });
})();