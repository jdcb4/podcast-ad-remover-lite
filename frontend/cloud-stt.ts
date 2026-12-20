import { byId } from './lib/dom';
const provider = byId('stt-provider', HTMLSelectElement);
const model = byId('stt-model', HTMLInputElement);
const route = byId('stt-route', HTMLInputElement);
const models: Record<string, [string, ...string[]]> = {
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
function update(reset: boolean) {
  const key = provider.value;
  if (key !== 'openai' && key !== 'gemini' && key !== 'openrouter')
    throw new Error('Unknown provider');
  const choices = models[key];
  if (!choices) throw new Error('Missing models');
  byId('stt-models').replaceChildren(...choices.map((id) => new Option(id, id)));
  byId('stt-route-row').hidden = provider.value !== 'openrouter';
  route.disabled = provider.value !== 'openrouter';
  byId('stt-help').textContent = descriptions[key];
  if (reset) {
    model.value = choices[0];
    route.value = provider.value === 'openrouter' ? 'deepinfra' : '';
  }
}
provider.addEventListener('change', () => update(true));
model.addEventListener('change', () => {
  if (model.value !== models.openrouter?.[0] && route.value === 'deepinfra') route.value = '';
});
update(false);
