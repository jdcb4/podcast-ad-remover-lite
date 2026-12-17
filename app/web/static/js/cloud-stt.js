(() => {
  const provider = document.getElementById('stt-provider');
  const model = document.getElementById('stt-model');
  const route = document.getElementById('stt-route');
  const models = {
    openrouter: [
      'openai/whisper-large-v3-turbo',
      'openai/whisper-large-v3',
      'microsoft/mai-transcribe-2.5',
      'qwen/qwen3-asr-0.6b',
    ],
    openai: ['whisper-1', 'gpt-4o-transcribe-diarize'],
    gemini: ['gemini-3.8-flash', 'gemini-3.6-flash', 'gemini-3.1-flash-lite'],
  };
  const descriptions = {
    openrouter:
      'A provider slug pins one route without fallback. Leave it empty to allow automatic routing and variable pricing.',
    openai: 'Only the listed models are enabled for timed transcription.',
    gemini:
      'Experimental. Choose a Gemini audio model with structured JSON output. Generated timestamps can drift.',
  };
  function update(reset) {
    const choices = models[provider.value];
    document
      .getElementById('stt-models')
      .replaceChildren(...choices.map((id) => new Option(id, id)));
    document.getElementById('stt-route-row').hidden = provider.value !== 'openrouter';
    route.disabled = provider.value !== 'openrouter';
    document.getElementById('stt-help').textContent = descriptions[provider.value];
    if (reset) {
      model.value = choices[0];
      route.value = provider.value === 'openrouter' ? 'deepinfra' : '';
    }
  }
  provider.addEventListener('change', () => update(true));
  model.addEventListener('change', () => {
    if (model.value !== models.openrouter[0] && route.value === 'deepinfra') route.value = '';
  });
  update(false);
})();
