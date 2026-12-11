(function () {
  const container = document.getElementById('panel-k9');
  const { el } = ReklamyUI;
  let episodeId = null;
  let job = null;

  const tags = (issues) => issues.map(i =>
    `<span class="tag ${i.level === 'error' ? 'tag--error' : 'tag--warn'}">${escapeHtml(i.text)}</span>`).join(' ');

  function sceneCard(sc) {
    const card = makeCard(`${sc.id} · ${sc.kind === 's2v' ? 'mówi do kamery (S2V)' : 'obraz animowany (WAN I2V)'} · ${sc.length_s} s`);
    const row = el('div', { className: 'btn-row' });
    row.style.alignItems = 'flex-start';
    if (sc.frame) {
      const img = el('img', { src: Api.reklamyFileUrl(episodeId, sc.frame), alt: '', title: 'klatka z karty 8' });
      img.style.cssText = 'height:260px;border-radius:4px;';
      row.appendChild(img);
    }
    if (sc.file) {
      const v = el('video', { controls: true, preload: 'none',
        src: `${Api.reklamyFileUrl(episodeId, sc.file)}&v=${encodeURIComponent(sc.created_at || '')}` });
      v.style.cssText = 'height:260px;border-radius:4px;background:#000;';
      row.appendChild(v);
    }
    card.appendChild(row);
    card.appendChild(el('div', { className: 'field-hint', textContent:
      `Opis ruchu: ${sc.motion || '—'}${sc.seed != null ? ` · seed ${sc.seed}` : ''}${sc.clips.length ? ` · odcinki WAN: ${sc.clips.length}` : ''}` }));
    if (sc.issues.length) card.appendChild(el('div', { innerHTML: tags(sc.issues) }));
    const act = el('div', { className: 'btn-row' });
    const again = el('button', { className: 'btn', textContent: sc.file ? 'Generuj ponownie (nowy seed)' : 'Generuj tę scenę' });
    again.addEventListener('click', () => job.run(() => Api.reklamyRunK9(episodeId, { mode: 'regenerate', scenes: [sc.id] })));
    act.appendChild(again);
    card.appendChild(act);
    return card;
  }

  async function load() {
    if (!episodeId) { ReklamyUI.empty(container, 'Wybierz albo utwórz reklamę (karta 1).'); return; }
    let episode, data;
    try {
      episode = await Api.reklamyEpisode(episodeId);
      if (!episode.approvals.k8) {
        container.innerHTML = '';
        container.appendChild(el('div', { className: 'panel-empty', textContent: 'Najpierw zatwierdź kartę 8 (Klatki).' }));
        return;
      }
      data = await Api.reklamyVideo(episodeId);
    } catch (err) { toastError(err); return; }
    container.innerHTML = '';
    job = ReklamyUI.jobCard({
      episodeId, phase: 'K9', title: 'Wideo',
      help: 'I2V: umT5 (główny venv) + WAN 2.2 (venv-wan), odcinki łączone ostatnią klatką w obrębie sceny — jak Rolki FB. '
        + 'S2V: ComfyUI (musi działać) — jak Rolki Wan Audio. Przed startem zwalniana jest Ollama; '
        + 'usługa Qwen może jeszcze trzymać GPU do 10 min po karcie 8.',
      buttons: [
        { label: 'Generuj brakujące / nieaktualne', primary: true, start: () => Api.reklamyRunK9(episodeId, { mode: 'generate' }) },
      ],
      onDone: () => load(),
    });
    container.appendChild(job.card);
    data.scenes.forEach(sc => container.appendChild(sceneCard(sc)));
    if (!data.scenes.length) container.appendChild(el('div', { className: 'panel-empty', textContent: 'Brak scen generowanych — tylko Twoje wideo.' }));
    container.appendChild(ReklamyUI.approvalCard({
      episodeId, card: 'k9', approvedAt: episode.approvals.k9,
      hint: 'Zatwierdź, gdy każda scena ma aktualne wideo. Karta 10 (Montaż) składa całość.',
      onChange: load,
    }));
  }

  registerPanel('k9', {
    onShow: (id) => { episodeId = id || null; load(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) load(); },
  });
})();
