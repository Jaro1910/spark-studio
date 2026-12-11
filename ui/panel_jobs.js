(function () {
  const container = document.getElementById('panel-jobs');

  function artifactSection(title, entries) {
    const wrap = document.createElement('div');
    wrap.innerHTML = `<div style="font-weight:600; margin: 12px 0 4px;">${escapeHtml(title)} (${entries.length})</div>`;
    const list = document.createElement('div');
    list.className = 'file-list';
    list.innerHTML = entries.length ? entries.map(f => `
      <div class="file-row">
        <span class="file-row__name">${escapeHtml(f.name)}</span>
        <span class="file-row__meta">${formatBytes(f.size_bytes)}</span>
      </div>
    `).join('') : '<div class="field-hint">— brak —</div>';
    wrap.appendChild(list);
    return wrap;
  }

  async function rangeCard(podcastId) {
    const card = makeCard('Uruchom zakres faz');

    if (!podcastId) {
      card.appendChild(Object.assign(document.createElement('div'), {
        className: 'panel-empty', textContent: 'Wybierz odcinek w górnym pasku, aby odpalić zakres faz.',
      }));
      return card;
    }

    const hint = document.createElement('div');
    hint.className = 'field-hint';
    hint.style.marginBottom = '8px';
    hint.textContent = 'Odpala fazy po kolei, używając ustawień już zapisanych w zakładkach. Zatrzymuje się na pierwszym błędzie (jak run_pipeline.py). Lista faz zależy od aktualnie wybranego trybu (Dialog/Rolki) w górnym pasku.';
    card.appendChild(hint);

    const mode = getCurrentPipelineMode();
    let phases;
    try {
      phases = await Api.phases(mode);
    } catch (err) {
      toastError(err);
      return card;
    }
    const runnablePhases = phases.filter(p => p !== 'F0');

    const grid = renderFieldGrid([
      { key: 'from_phase', label: 'Od fazy', type: 'select', value: runnablePhases[0],
        options: runnablePhases },
      { key: 'to_phase', label: 'Do fazy (włącznie)', type: 'select', value: runnablePhases[runnablePhases.length - 1],
        options: runnablePhases },
    ]);
    card.appendChild(grid);

    const runRow = document.createElement('div');
    runRow.className = 'btn-row';
    runRow.innerHTML = `
      <button class="btn btn--primary" id="range-run">Uruchom zakres</button>
      <span id="range-run-status"></span>
    `;
    card.appendChild(runRow);

    const progressList = document.createElement('div');
    progressList.className = 'file-list';
    progressList.style.marginTop = '8px';
    card.appendChild(progressList);

    function renderProgress(rangeJob) {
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

    document.getElementById('range-run').addEventListener('click', async (e) => {
      const button = e.target;
      const statusSpan = document.getElementById('range-run-status');
      const values = readFieldGrid(grid);
      if (runnablePhases.indexOf(values.to_phase) < runnablePhases.indexOf(values.from_phase)) {
        toast('"Do fazy" musi być >= "Od fazy".', 'error');
        return;
      }
      setBusy(button, true, 'W toku…');
      statusSpan.innerHTML = statusTag('running');
      try {
        const rangeJob = await runRangeAndPoll(podcastId, values.from_phase, values.to_phase, (rj) => {
          statusSpan.innerHTML = statusTag(rj.status);
          renderProgress(rj);
        });
        if (rangeJob.status === 'done') toast(`Zakres ${values.from_phase}–${values.to_phase} zakończony.`, 'ok');
        else toastError(new Error(rangeJob.error || 'Zakres zakończony błędem — sprawdź log faz poniżej.'));
      } catch (err) {
        toastError(err);
      } finally {
        setBusy(button, false);
      }
    });

    return card;
  }

  async function render(podcastId) {
    container.innerHTML = '';

    container.appendChild(await rangeCard(podcastId));

    const jobsCard = makeCard('Historia uruchomień');
    try {
      const jobs = await Api.jobs(podcastId || undefined);
      if (!jobs.length) {
        jobsCard.appendChild(Object.assign(document.createElement('div'), {
          className: 'field-hint', textContent: 'Brak zarejestrowanych jobów.',
        }));
      } else {
        const table = document.createElement('table');
        table.className = 'list-table';
        table.innerHTML = `
          <thead><tr><th>Faza</th><th>Odcinek</th><th>Status</th><th>Start</th><th>Koniec</th><th></th></tr></thead>
          <tbody>
            ${jobs.map(j => `
              <tr>
                <td class="mono">${escapeHtml(j.phase)}</td>
                <td class="mono">${escapeHtml(j.podcast_id)}</td>
                <td>${statusTag(j.status)}</td>
                <td>${formatTime(j.started_at)}</td>
                <td>${formatTime(j.finished_at)}</td>
                <td>${j.error ? `<span class="tag tag--error" title="${escapeHtml(j.error)}">błąd startu</span>` : ''}</td>
              </tr>
            `).join('')}
          </tbody>
        `;
        jobsCard.appendChild(table);
      }
    } catch (err) {
      toastError(err);
    }
    container.appendChild(jobsCard);

    if (!podcastId) {
      container.appendChild(Object.assign(document.createElement('div'), {
        className: 'panel-empty', textContent: 'Wybierz odcinek w górnym pasku, aby zobaczyć artefakty.',
      }));
      return;
    }

    const artifactsCard = makeCard(`Artefakty — ${podcastId}`);
    try {
      const artifacts = await Api.artifacts(podcastId);
      artifactsCard.appendChild(artifactSection('raw', artifacts.raw));
      artifactsCard.appendChild(artifactSection('scenario', artifacts.scenario));
      artifactsCard.appendChild(artifactSection('keyframes', artifacts.keyframes));
      artifactsCard.appendChild(artifactSection('audio', artifacts.audio));
      artifactsCard.appendChild(artifactSection('embeds', artifacts.embeds));
      artifactsCard.appendChild(artifactSection('clips', artifacts.clips));
      artifactsCard.appendChild(artifactSection('final', artifacts.final));
    } catch (err) {
      toastError(err);
    }
    container.appendChild(artifactsCard);
  }

  registerPanel('jobs', {
    onShow: (podcastId) => render(podcastId),
    onPodcastChange: (podcastId) => render(podcastId),
  });
})();