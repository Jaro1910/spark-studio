(function () {
  const container = document.getElementById('panel-f2n_kf');

  async function loadScenes(podcastId) {
    try {
      const res = await fetch(`${apiBaseUrl()}/files/${podcastId}/scenario/scenes.json`, { cache: 'no-store' });
      if (!res.ok) return null;
      return await res.json();
    } catch {
      return null;
    }
  }

  function renderGallery(podcastId, data, existingGrid) {
    if (!data || !data.scenes || !data.scenes.length) {
      const empty = document.createElement('div');
      empty.innerHTML = '<div class="field-hint">Brak scen — odpal najpierw F1n/F3n/F4n_split/F2n.</div>';
      return empty;
    }

    const grid = existingGrid || document.createElement('div');
    if (!existingGrid) {
      grid.style.display = 'grid';
      grid.style.gridTemplateColumns = 'repeat(auto-fill, minmax(180px, 1fr))';
      grid.style.gap = '12px';
      grid.style.marginTop = '8px';
    }

    for (const s of data.scenes) {
      for (const sub of (s.subscenes || [])) {
        const cellKey = `${s.scene_index}_${sub.subscene_index}`;
        let cell = grid.querySelector(`[data-cell-key="${cellKey}"]`);
        const alreadyHasImage = cell && cell.dataset.hasImage === '1';

        if (alreadyHasImage) continue;

        if (!cell) {
          cell = document.createElement('div');
          cell.dataset.cellKey = cellKey;
          grid.appendChild(cell);
        }

        if (sub.image_path) {
          const filename = sub.image_path.split(/[\\/]/).pop();
          cell.innerHTML = `
            <img src="${apiBaseUrl()}/files/${podcastId}/raw/${filename}"
                 style="width:100%; border-radius:6px; display:block;"
                 alt="scena ${s.scene_index}/${sub.subscene_index}">
            <div class="field-hint" style="margin-top:4px;">scena ${s.scene_index} / ${sub.subscene_index}</div>
          `;
          cell.dataset.hasImage = '1';
        } else {
          cell.innerHTML = `
            <div style="width:100%; aspect-ratio:1; background:var(--surface-2); border-radius:6px;
                        display:flex; align-items:center; justify-content:center; color:var(--text-faint);">
              ${s.scene_index}/${sub.subscene_index}
            </div>
          `;
        }
      }
    }
    return grid;
  }

  async function render(podcastId) {
    container.innerHTML = '';

    const infoCard = makeCard("F2n · Keyframe'y — Qwen Image");
    infoCard.appendChild(Object.assign(document.createElement('div'), {
      className: 'field-hint',
      textContent: "Generuje jeden obraz per scena (prompt = opis wizualny z F2n + preset stylu). Subprocess osobny od torch (jak F2 dialogowe) — nie odpalaj równolegle z F3n/F4n/F6n na tym samym GPU.",
    }));
    container.appendChild(infoCard);

    if (!podcastId) {
      container.appendChild(Object.assign(document.createElement('div'), {
        className: 'panel-empty', textContent: 'Wybierz odcinek w górnym pasku.',
      }));
      return;
    }

    let presets, baseSettings, override;
    try {
      [presets, baseSettings, override] = await Promise.all([
        Api.narrationImageStylePresets(),
        Api.keyframeSettings(),
        Api.configGet(podcastId),
      ]);
    } catch (err) {
      toastError(err);
      return;
    }

    const settings = { ...baseSettings, ...((override && override.image_gen) || {}) };

    const genCard = makeCard(`Parametry generacji — odcinek ${podcastId}`);
    const genCardHint = document.createElement('div');
    genCardHint.className = 'field-hint';
    genCardHint.style.marginBottom = '8px';
    genCardHint.textContent = 'To samo ustawienie widoczne w zakładce F2 dialogowej (image_gen.*) — zmiana tutaj wpływa na oba tryby dla tego odcinka.';
    genCard.appendChild(genCardHint);
    const genGrid = renderFieldGrid([
      { key: 'steps', label: 'steps', type: 'number', value: settings.steps,
        hint: 'Qwen Image zwykle nie potrzebuje 30+ kroków — 8-15 jest zazwyczaj wystarczające, wyżej to głównie dłuższy czas generacji bez wyraźnej poprawy jakości.' },
      { key: 'cfg_scale', label: 'cfg_scale', type: 'number', value: settings.cfg_scale, step: '0.1' },
      { key: 'sample_method', label: 'sample_method', type: 'text', value: settings.sample_method },
      { key: 'hires_scale', label: 'hires_scale', type: 'number', value: settings.hires_scale, step: '0.1' },
      { key: 'seed', label: 'seed', type: 'number', value: settings.seed },
      { key: 'width', label: 'width', type: 'number', value: settings.width },
      { key: 'height', label: 'height', type: 'number', value: settings.height },
      { key: 'flow_shift', label: 'flow_shift', type: 'number', value: settings.flow_shift },
    ]);
    genCard.appendChild(genGrid);

    const genSaveRow = document.createElement('div');
    genSaveRow.className = 'btn-row';
    genSaveRow.innerHTML = `<button class="btn btn--primary" id="f2nkf-gen-save">Zapisz dla tego odcinka</button>`;
    genCard.appendChild(genSaveRow);
    container.appendChild(genCard);

    document.getElementById('f2nkf-gen-save').addEventListener('click', async (e) => {
      const button = e.target;
      const values = readFieldGrid(genGrid);
      setBusy(button, true, 'Zapisuję…');
      try {
        const fullOverride = { ...override, image_gen: { ...(override.image_gen || {}), ...values } };
        await Api.configSet(podcastId, fullOverride);
        override = fullOverride;
        toast('Zapisano parametry generacji dla tego odcinka.', 'ok');
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });

    const runCard = makeCard('Uruchom F2n · Keyframe\'y');
    const styleRow = document.createElement('div');
    styleRow.className = 'field';
    styleRow.style.maxWidth = '420px';
    styleRow.style.marginBottom = '10px';
    styleRow.innerHTML = `
      <label for="f2nkf-style">Styl obrazu</label>
      <select id="f2nkf-style">
        <option value="">— użyj domyślnego z configu —</option>
        ${presets.map(p => `<option value="${escapeHtml(p.key)}">${escapeHtml(p.label)}</option>`).join('')}
      </select>
      <span class="field-hint" id="f2nkf-style-preview"></span>
    `;
    runCard.appendChild(styleRow);

    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <button class="btn btn--primary" id="f2nkf-run">Run F2n · Keyframe'y</button>
      <span id="f2nkf-run-status"></span>
    `;
    runCard.appendChild(runRow);
    const log = makeLogBox('f2nkf-log');
    runCard.appendChild(log);
    container.appendChild(runCard);

    document.getElementById('f2nkf-style').addEventListener('change', (e) => {
      const preset = presets.find(p => p.key === e.target.value);
      document.getElementById('f2nkf-style-preview').textContent = preset ? preset.suffix : '';
    });

    const galleryCard = makeCard('Galeria keyframe\'ów');
    const galleryBody = document.createElement('div');
    galleryBody.id = 'f2nkf-gallery-body';
    galleryBody.innerHTML = '<div class="field-hint">Wczytywanie…</div>';
    galleryCard.appendChild(galleryBody);
    container.appendChild(galleryCard);

    let galleryGrid = null;

    async function refreshGallery() {
      const data = await loadScenes(podcastId);
      if (galleryGrid) {
        renderGallery(podcastId, data, galleryGrid);
        return;
      }
      galleryBody.innerHTML = '';
      const built = renderGallery(podcastId, data, null);
      galleryBody.appendChild(built);
      if (data && data.scenes && data.scenes.length) {
        galleryGrid = built;
      }
    }
    refreshGallery();

    const runButton = document.getElementById('f2nkf-run');
    const statusSpan = document.getElementById('f2nkf-run-status');

    function handleJobOutcome(job) {
      if (job.status === 'done') {
        toast("F2n · Keyframe'y zakończone.", 'ok');
        refreshGallery();
      } else {
        toastError(new Error(job.error || "F2n · Keyframe'y zakończone błędem — sprawdź log subprocesu."));
      }
    }

    function onProgressUpdate(j) {
      statusSpan.innerHTML = statusTag(j.status);
      updateLogBox(log, j);
      refreshGallery();
    }

    (async () => {
      setBusy(runButton, true, 'W toku…');
      const resumed = await resumeRunningPhaseJob('F2n_kf', podcastId, onProgressUpdate);
      if (resumed === null) { setBusy(runButton, false); return; }
      handleJobOutcome(resumed);
      setBusy(runButton, false);
    })();

    runButton.addEventListener('click', async (e) => {
      const button = e.target;
      const styleVal = document.getElementById('f2nkf-style').value;
      setBusy(button, true, 'W toku…');
      statusSpan.innerHTML = statusTag('running');
      try {
        const extra = styleVal ? { style: styleVal } : {};
        const job = await runPhaseAndPoll('F2n_kf', podcastId, extra, onProgressUpdate);
        handleJobOutcome(job);
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });
  }

  registerPanel('f2n_kf', {
    onShow: (podcastId) => render(podcastId),
    onPodcastChange: (podcastId) => render(podcastId),
  });
})();
