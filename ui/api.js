
function apiBaseUrl() {
  const input = document.getElementById('api-base-url');
  const value = (input && input.value || '').trim();
  return value.replace(/\/+$/, '');
}

function buildQuery(params) {
  if (!params) return '';
  const usp = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null) continue;
    if (Array.isArray(value)) {
      for (const v of value) usp.append(key, v);
    } else {
      usp.append(key, value);
    }
  }
  const qs = usp.toString();
  return qs ? `?${qs}` : '';
}

async function apiFetch(path, { method = 'GET', query, body, isFormData = false } = {}) {
  const url = apiBaseUrl() + path + buildQuery(query);
  const opts = { method, headers: {} };

  if (isFormData) {
    opts.body = body;
  } else if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }

  let response;
  try {
    response = await fetch(url, opts);
  } catch (err) {
    throw new Error(`Nie można połączyć z API (${url}): ${err.message}`);
  }

  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    let data = null;
    try {
      data = await response.json();
      if (data && data.detail) detail = data.detail;
    } catch {  }
    if (response.status === 409 && data && data.paid_confirm) {
      if (!confirm(detail)) throw new Error('anulowano');
      return apiFetch(path, { method, query: { ...(query || {}), paid_ok: 1 }, body, isFormData });
    }
    throw new Error(detail);
  }

  if (response.status === 204) return null;
  const text = await response.text();
  if (!text) return null;
  return JSON.parse(text);
}

const Api = {
  get(path, query) { return apiFetch(path, { method: 'GET', query }); },
  post(path, { query, body } = {}) { return apiFetch(path, { method: 'POST', query, body }); },
  postForm(path, formData) { return apiFetch(path, { method: 'POST', isFormData: true, body: formData }); },
  del(path, query) { return apiFetch(path, { method: 'DELETE', query }); },

  async jobLog(jobId) {
    const res = await fetch(`${apiBaseUrl()}/jobs/${encodeURIComponent(jobId)}/log`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.text();
  },

  async ping() {
    try {
      await apiFetch('/phases');
      return true;
    } catch {
      return false;
    }
  },

  ingestLanguages() { return this.get('/ingest/languages'); },
  ingestCultures() { return this.get('/ingest/cultures'); },
  ingestExtensions() { return this.get('/ingest/extensions'); },
  ingest(formData) { return this.postForm('/ingest', formData); },

  llmModels() { return this.get('/llm/models'); },
  llmStages() { return this.get('/llm/stages'); },
  llmSettings() { return this.get('/llm/settings'); },

  dialogSettings() { return this.get('/dialog/settings'); },
  dialogGenders() { return this.get('/dialog/genders'); },

  keyframeManualSlots() { return this.get('/keyframes/manual'); },
  keyframeSettings() { return this.get('/keyframes/settings'); },

  speakersBuiltin() { return this.get('/speakers/builtin'); },
  voices() { return this.get('/voices'); },
  uploadVoice(formData) { return this.postForm('/voices', formData); },
  deleteVoice(filename) { return this.del(`/voices/${encodeURIComponent(filename)}`); },

  videoGenSettings() { return this.get('/video_gen/settings'); },
  attentionBackends() { return this.get('/video_gen/attention_backends'); },

  assemblySettings() { return this.get('/assembly/settings'); },

  narrationSettings() { return this.get('/narration/settings'); },
  narrationImageStylePresets() { return this.get('/narration/image_style_presets'); },
  narrationMotionEffects() { return this.get('/narration/motion_effects'); },
  narrationToneChoices() { return this.get('/narration/tone_choices'); },

  reelsCultures() { return this.get('/reels/cultures'); },
  reelsEpisodes() { return this.get('/reels/episodes'); },
  reelsIngest(formData) { return this.postForm('/reels/ingest', formData); },
  reelsCandidates(episodeId) {
    return this.get(`/reels/candidates/${encodeURIComponent(episodeId)}`);
  },
  reelsSelectCandidate(episodeId, candidateId, body) {
    return this.post(
      `/reels/candidates/${encodeURIComponent(episodeId)}/select`,
      { body: { candidate_id: candidateId, ...body } },
    );
  },
  reelsRunR1(episodeId, { min_candidates, max_candidates } = {}) {
    return this.post(`/reels/run_r1/${encodeURIComponent(episodeId)}`, {
      query: { min_candidates, max_candidates },
    });
  },
  reelsKeyframeSettingsGet() { return this.get('/reels/keyframe_settings'); },
  reelsKeyframeSettingsSet(body) { return this.post('/reels/keyframe_settings', { body }); },
  reelsKeyframeUrl(episodeId, candId, sceneId) {
    return `${apiBaseUrl()}/reels/keyframe/${encodeURIComponent(episodeId)}`
      + `/${encodeURIComponent(candId)}/${encodeURIComponent(sceneId)}?t=${Date.now()}`;
  },
  reelsAudioUrl(episodeId, candId, sceneId) {
    return `${apiBaseUrl()}/reels/audio/${encodeURIComponent(episodeId)}`
      + `/${encodeURIComponent(candId)}/${encodeURIComponent(sceneId)}?t=${Date.now()}`;
  },
  reelsRunR4(episodeId, { candidate_id, only_scene } = {}) {
    return this.post(`/reels/run_r4/${encodeURIComponent(episodeId)}`, {
      query: { candidate_id, only_scene },
    });
  },
  reelsRunR3(episodeId, { candidate_id, only_scene, per_scene, mode } = {}) {
    return this.post(`/reels/run_r3/${encodeURIComponent(episodeId)}`, {
      query: { candidate_id, only_scene, per_scene, mode },
    });
  },
  reelsRunR2(episodeId, { candidate_id, only_scene } = {}) {
    return this.post(`/reels/run_r2/${encodeURIComponent(episodeId)}`, {
      query: { candidate_id, only_scene },
    });
  },
  reelsFonts() { return this.get('/reels/fonts'); },
  reelsSubtitlesGet(episodeId) {
    return this.get(`/reels/subtitles/${encodeURIComponent(episodeId)}`);
  },
  reelsSubtitlesSet(episodeId, settings) {
    return this.post(`/reels/subtitles/${encodeURIComponent(episodeId)}`, {
      body: { settings },
    });
  },
  reelsSubtitlePreviewUrl(opts = {}) {
    const q = new URLSearchParams({
      text: opts.text || 'Trzy slowa naraz',
      font_path: opts.font_path || '',
      font_size: String(opts.font_size || 46),
      width: String(opts.width || 720),
      text_color: opts.text_color || '#FFFFFF',
      outline_color: opts.outline_color || '#000000',
      outline_width: String(opts.outline_width ?? 0),
      glow: opts.glow ? 'true' : 'false',
      glow_color: opts.glow_color || '#FFC864',
      glow_radius: String(opts.glow_radius ?? 0),
      rotation: String(opts.rotation ?? 0),
    });
    return `${apiBaseUrl()}/reels/subtitle_preview?${q.toString()}&t=${Date.now()}`;
  },
  reelsRunAll(episodeId, { candidate_id, assembly, from_phase, to_phase,
                           min_candidates, max_candidates } = {}) {
    return this.post(`/reels/run_all/${encodeURIComponent(episodeId)}`, {
      query: { candidate_id, assembly, from_phase, to_phase,
               min_candidates, max_candidates },
    });
  },
  reelsRunR7(episodeId, { candidate_id, only_scene, scenes_only, no_resume } = {}) {
    return this.post(`/reels/run_r7/${encodeURIComponent(episodeId)}`, {
      query: { candidate_id, only_scene, scenes_only, no_resume },
    });
  },
  reelsFinalUrl(episodeId, candId) {
    return `${apiBaseUrl()}/reels/final/${encodeURIComponent(episodeId)}`
      + `/${encodeURIComponent(candId)}?t=${Date.now()}`;
  },
  reelsSegmentUrl(episodeId, candId, sceneId) {
    return `${apiBaseUrl()}/reels/segment/${encodeURIComponent(episodeId)}`
      + `/${encodeURIComponent(candId)}/${encodeURIComponent(sceneId)}?t=${Date.now()}`;
  },
  reelsClearPhase(episodeId, phase, { candidate_id } = {}) {
    return this.post(`/reels/clear/${encodeURIComponent(episodeId)}/${encodeURIComponent(phase)}`, {
      query: candidate_id ? { candidate_id } : {},
    });
  },
  reelsRunR6(episodeId, {
    candidate_id, only_scene, device, max_clips, steps, guidance, no_resume,
    engine, audio_sync, max_frames, offload,
  } = {}) {
    return this.post(`/reels/run_r6/${encodeURIComponent(episodeId)}`, {
      query: {
        candidate_id, only_scene, device, max_clips, steps, guidance, no_resume,
        engine, audio_sync, max_frames, offload,
      },
    });
  },
  reelsRunR6Embed(episodeId, { candidate_id, force_all } = {}) {
    return this.post(`/reels/run_r6e/${encodeURIComponent(episodeId)}`, {
      query: { candidate_id, force_all },
    });
  },
  reelsClipUrl(episodeId, candId, clipId) {
    return `${apiBaseUrl()}/reels/clip/${encodeURIComponent(episodeId)}`
      + `/${encodeURIComponent(candId)}/${encodeURIComponent(clipId)}?t=${Date.now()}`;
  },
  reelsRunR5(episodeId, { candidate_id, only_scene } = {}) {
    return this.post(`/reels/run_r5/${encodeURIComponent(episodeId)}`, {
      query: { candidate_id, only_scene },
    });
  },
  reelsTtsVoiceGet(episodeId) {
    return this.get(`/reels/tts_voice/${encodeURIComponent(episodeId)}`);
  },
  reelsTtsVoiceSet(episodeId, wav) {
    return this.post(`/reels/tts_voice/${encodeURIComponent(episodeId)}`, {
      body: { wav },
    });
  },


  apiVideoCultures() { return this.get('/api_video/cultures'); },
  apiVideoEpisodes() { return this.get('/api_video/episodes'); },
  apiVideoModels() { return this.get('/api_video/models'); },
  apiVideoIngest(formData) { return this.postForm('/api_video/ingest', formData); },
  apiVideoCandidates(episodeId) {
    return this.get(`/api_video/candidates/${encodeURIComponent(episodeId)}`);
  },
  apiVideoSelectCandidate(episodeId, candidateId, body) {
    return this.post(`/api_video/candidates/${encodeURIComponent(episodeId)}/select`,
      { body: { candidate_id: candidateId, ...body } });
  },
  apiVideoRunA1(episodeId, { min_candidates, max_candidates } = {}) {
    return this.post(`/api_video/run_a1/${encodeURIComponent(episodeId)}`,
      { query: { min_candidates, max_candidates } });
  },
  apiVideoRunA3(episodeId, { candidate_id, only_scene, mode } = {}) {
    return this.post(`/api_video/run_a3/${encodeURIComponent(episodeId)}`,
      { query: { candidate_id, only_scene, mode } });
  },
  apiVideoRunA5(episodeId, { candidate_id, only_scene } = {}) {
    return this.post(`/api_video/run_a5/${encodeURIComponent(episodeId)}`,
      { query: { candidate_id, only_scene } });
  },
  apiVideoRunA6(episodeId, { candidate_id, only_scene, max_scenes, no_resume } = {}) {
    return this.post(`/api_video/run_a6/${encodeURIComponent(episodeId)}`,
      { query: { candidate_id, only_scene, max_scenes, no_resume } });
  },
  apiVideoRunA7(episodeId, { candidate_id, no_resume } = {}) {
    return this.post(`/api_video/run_a7/${encodeURIComponent(episodeId)}`,
      { query: { candidate_id, no_resume } });
  },
  apiVideoRunAll(episodeId, { candidate_id, from_phase, to_phase } = {}) {
    return this.post(`/api_video/run_all/${encodeURIComponent(episodeId)}`,
      { query: { candidate_id, from_phase, to_phase } });
  },
  apiVideoModelSettingsGet(episodeId) {
    return this.get(`/api_video/model_settings/${encodeURIComponent(episodeId)}`);
  },
  apiVideoModelSettingsSet(episodeId, provider, model) {
    return this.post(`/api_video/model_settings/${encodeURIComponent(episodeId)}`, {
      body: { provider, model },
    });
  },
  apiVideoKeyframeUrl(episodeId, candId, sceneId) {
    return `${apiBaseUrl()}/api_video/keyframe/${encodeURIComponent(episodeId)}`
      + `/${encodeURIComponent(candId)}/${encodeURIComponent(sceneId)}?t=${Date.now()}`;
  },
  apiVideoClipUrl(episodeId, candId, sceneId) {
    return `${apiBaseUrl()}/api_video/clip/${encodeURIComponent(episodeId)}`
      + `/${encodeURIComponent(candId)}/${encodeURIComponent(sceneId)}?t=${Date.now()}`;
  },
  apiVideoFinalUrl(episodeId, candId) {
    return `${apiBaseUrl()}/api_video/final/${encodeURIComponent(episodeId)}`
      + `/${encodeURIComponent(candId)}?t=${Date.now()}`;
  },
  wanAudioCultures() { return this.get('/wan_audio/cultures'); },
  wanAudioEpisodes() { return this.get('/wan_audio/episodes'); },
  wanAudioIngest(formData) { return this.postForm('/wan_audio/ingest', formData); },
  wanAudioCandidates(episodeId) {
    return this.get(`/wan_audio/candidates/${encodeURIComponent(episodeId)}`);
  },
  wanAudioSelectCandidate(episodeId, candidateId, body) {
    return this.post(
      `/wan_audio/candidates/${encodeURIComponent(episodeId)}/select`,
      { body: { candidate_id: candidateId, ...body } },
    );
  },
  wanAudioRunW1(episodeId, { min_candidates, max_candidates } = {}) {
    return this.post(`/wan_audio/run_w1/${encodeURIComponent(episodeId)}`, {
      query: { min_candidates, max_candidates },
    });
  },
  wanAudioKeyframeSettingsGet() { return this.get('/wan_audio/keyframe_settings'); },
  wanAudioKeyframeSettingsSet(body) { return this.post('/wan_audio/keyframe_settings', { body }); },
  wanAudioKeyframeUrl(episodeId, candId, sceneId) {
    return `${apiBaseUrl()}/wan_audio/keyframe/${encodeURIComponent(episodeId)}`
      + `/${encodeURIComponent(candId)}/${encodeURIComponent(sceneId)}?t=${Date.now()}`;
  },
  wanAudioAudioUrl(episodeId, candId, sceneId) {
    return `${apiBaseUrl()}/wan_audio/audio/${encodeURIComponent(episodeId)}`
      + `/${encodeURIComponent(candId)}/${encodeURIComponent(sceneId)}?t=${Date.now()}`;
  },
  wanAudioRunW4(episodeId, { candidate_id, only_scene } = {}) {
    return this.post(`/wan_audio/run_w4/${encodeURIComponent(episodeId)}`, {
      query: { candidate_id, only_scene },
    });
  },
  wanAudioRunW3(episodeId, { candidate_id, only_scene, per_scene, mode } = {}) {
    return this.post(`/wan_audio/run_w3/${encodeURIComponent(episodeId)}`, {
      query: { candidate_id, only_scene, per_scene, mode },
    });
  },
  wanAudioRunW2(episodeId, { candidate_id, only_scene } = {}) {
    return this.post(`/wan_audio/run_w2/${encodeURIComponent(episodeId)}`, {
      query: { candidate_id, only_scene },
    });
  },
  wanAudioRunW3Gemini(episodeId, { candidate_id, only_scene } = {}) {
    return this.post(`/wan_audio/run_w3_gemini/${encodeURIComponent(episodeId)}`, {
      query: { candidate_id, only_scene },
    });
  },
  wanAudioFonts() { return this.get('/wan_audio/fonts'); },
  wanAudioSubtitlesGet(episodeId) {
    return this.get(`/wan_audio/subtitles/${encodeURIComponent(episodeId)}`);
  },
  wanAudioSubtitlesSet(episodeId, settings) {
    return this.post(`/wan_audio/subtitles/${encodeURIComponent(episodeId)}`, {
      body: { settings },
    });
  },
  wanAudioSubtitlePreviewUrl(opts = {}) {
    const q = new URLSearchParams({
      text: opts.text || 'Trzy slowa naraz',
      font_path: opts.font_path || '',
      font_size: String(opts.font_size || 46),
      width: String(opts.width || 720),
      text_color: opts.text_color || '#FFFFFF',
      outline_color: opts.outline_color || '#000000',
      outline_width: String(opts.outline_width ?? 0),
      glow: opts.glow ? 'true' : 'false',
      glow_color: opts.glow_color || '#FFC864',
      glow_radius: String(opts.glow_radius ?? 0),
      rotation: String(opts.rotation ?? 0),
    });
    return `${apiBaseUrl()}/wan_audio/subtitle_preview?${q.toString()}&t=${Date.now()}`;
  },
  wanAudioRunAll(episodeId, { candidate_id, assembly, from_phase, to_phase,
                             min_candidates, max_candidates } = {}) {
    return this.post(`/wan_audio/run_all/${encodeURIComponent(episodeId)}`, {
      query: { candidate_id, assembly, from_phase, to_phase,
               min_candidates, max_candidates },
    });
  },
  wanAudioRunW7(episodeId, {
    candidate_id, only_scene, scenes_only, no_resume, upscale, seedvr2, skip_black_hold,
  } = {}) {
    return this.post(`/wan_audio/run_w7/${encodeURIComponent(episodeId)}`, {
      query: { candidate_id, only_scene, scenes_only, no_resume, upscale, seedvr2, skip_black_hold },
    });
  },
  wanAudioFinalUrl(episodeId, candId) {
    return `${apiBaseUrl()}/wan_audio/final/${encodeURIComponent(episodeId)}`
      + `/${encodeURIComponent(candId)}?t=${Date.now()}`;
  },
  wanAudioSegmentUrl(episodeId, candId, sceneId) {
    return `${apiBaseUrl()}/wan_audio/segment/${encodeURIComponent(episodeId)}`
      + `/${encodeURIComponent(candId)}/${encodeURIComponent(sceneId)}?t=${Date.now()}`;
  },
  wanAudioClearPhase(episodeId, phase, { candidate_id } = {}) {
    return this.post(`/wan_audio/clear/${encodeURIComponent(episodeId)}/${encodeURIComponent(phase)}`, {
      query: candidate_id ? { candidate_id } : {},
    });
  },
  wanAudioRunW6(episodeId, {
    candidate_id, only_scene, max_clips, use_lora, width, height, no_resume,
  } = {}) {
    return this.post(`/wan_audio/run_w6/${encodeURIComponent(episodeId)}`, {
      query: { candidate_id, only_scene, max_clips, use_lora, width, height, no_resume },
    });
  },
  wanAudioClipUrl(episodeId, candId, clipId) {
    return `${apiBaseUrl()}/wan_audio/clip/${encodeURIComponent(episodeId)}`
      + `/${encodeURIComponent(candId)}/${encodeURIComponent(clipId)}?t=${Date.now()}`;
  },
  wanAudioRunW5(episodeId, { candidate_id, only_scene } = {}) {
    return this.post(`/wan_audio/run_w5/${encodeURIComponent(episodeId)}`, {
      query: { candidate_id, only_scene },
    });
  },
  wanAudioTtsVoiceGet(episodeId) {
    return this.get(`/wan_audio/tts_voice/${encodeURIComponent(episodeId)}`);
  },
  wanAudioTtsVoiceSet(episodeId, wav) {
    return this.post(`/wan_audio/tts_voice/${encodeURIComponent(episodeId)}`, {
      body: { wav },
    });
  },
  wanAudioVideoResolutionGet(episodeId) {
    return this.get(`/wan_audio/video_resolution/${encodeURIComponent(episodeId)}`);
  },
  wanAudioVideoResolutionSet(episodeId, width, height) {
    return this.post(`/wan_audio/video_resolution/${encodeURIComponent(episodeId)}`, {
      body: { width, height },
    });
  },
  wanAudioUpscaleGet(episodeId) {
    return this.get(`/wan_audio/upscale_settings/${encodeURIComponent(episodeId)}`);
  },
  wanAudioUpscaleSet(episodeId, upscale, seedvr2, skipBlackHold) {
    return this.post(`/wan_audio/upscale_settings/${encodeURIComponent(episodeId)}`, {
      body: { upscale, seedvr2, skip_black_hold: skipBlackHold },
    });
  },

  podcasts() { return this.get('/podcasts'); },
  artifacts(podcastId) { return this.get(`/artifacts/${encodeURIComponent(podcastId)}`); },
  configGet(podcastId) { return this.get(`/config/${encodeURIComponent(podcastId)}`); },
  configSet(podcastId, override) { return this.post(`/config/${encodeURIComponent(podcastId)}`, { body: override }); },
  configDelete(podcastId) { return this.del(`/config/${encodeURIComponent(podcastId)}`); },

  phases(mode) { return this.get('/phases', mode ? { mode } : undefined); },
  runPhase(phase, podcastId, extra = {}) {
    return this.post(`/run/${phase}`, { query: { podcast_id: podcastId, ...extra } });
  },
  jobStatus(jobId) { return this.get(`/status/${encodeURIComponent(jobId)}`); },
  jobs(podcastId) { return this.get('/jobs', podcastId ? { podcast_id: podcastId } : undefined); },
  runRange(podcastId, fromPhase, toPhase) {
    return this.post('/run_range', { query: { podcast_id: podcastId, from_phase: fromPhase, to_phase: toPhase } });
  },
  rangeStatus(rangeJobId) { return this.get(`/run_range/${encodeURIComponent(rangeJobId)}`); },
};