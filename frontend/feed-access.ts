import { byId } from './lib/dom';
const form = byId('feed-access-form', HTMLFormElement);
const authEnabled = form.dataset.authEnabled === 'true';
form.addEventListener('submit', validateFeedAuth);
const feedAuthCheckbox = byId('enable_feed_auth', HTMLInputElement);
const feedAuthContainer = document.getElementById('feed_auth_container');
const feedAuthIntegrated = document.getElementById('feed_auth_integrated');
const feedAuthStandalone = document.getElementById('feed_auth_standalone');

function updateFeedAuthVisibility() {
  if (!feedAuthContainer) return;
  feedAuthContainer.style.display = feedAuthCheckbox.checked ? 'block' : 'none';
  if (!feedAuthCheckbox.checked) return;
  if (feedAuthIntegrated) feedAuthIntegrated.style.display = authEnabled ? 'flex' : 'none';
  if (feedAuthStandalone) feedAuthStandalone.style.display = authEnabled ? 'none' : 'grid';
}

function validateFeedAuth(event: SubmitEvent) {
  if (!feedAuthCheckbox.checked || authEnabled) return;
  const user = byId('feed_username', HTMLInputElement).value.trim();
  const pass = byId('feed_password', HTMLInputElement).value;
  const hasExistingPass =
    byId('feed_password', HTMLInputElement).dataset.passwordConfigured === 'true';
  if (!user || (!pass && !hasExistingPass)) {
    appToast(
      'Standalone feed protection requires both a username and password. Your changes have not been saved.',
      { type: 'warning', timeout: 7000 },
    );
    event.preventDefault();
  }
}

feedAuthCheckbox.addEventListener('change', updateFeedAuthVisibility);
updateFeedAuthVisibility();
