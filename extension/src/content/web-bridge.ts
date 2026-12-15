// Bridge running ONLY on the configured RESII web app origin to auto-pair when signed in.

let pairingRequested = false;

function requestPairingIfNeeded() {
  if (pairingRequested || typeof chrome === 'undefined' || !chrome.runtime?.sendMessage) {
    return;
  }
  chrome.runtime.sendMessage({ type: 'GET_STATE' }, (response) => {
    if (chrome.runtime.lastError) return;
    if (!response?.data?.isConnected) {
      pairingRequested = true;
      window.postMessage({ type: 'RESII_EXT_NEEDS_PAIRING' }, window.location.origin);
    }
  });
}

window.addEventListener('message', (event) => {
  if (event.source !== window || event.origin !== window.location.origin) {
    return;
  }
  if (event.data?.type === 'RESII_EXT_PAIR_CODE' && typeof event.data.pairingCode === 'string' && event.data.pairingCode) {
    chrome.runtime.sendMessage(
      { type: 'PAIR_EXTENSION', payload: { pairingCode: event.data.pairingCode } },
      (res) => {
        if (!res?.success) {
          pairingRequested = false;
        }
        window.postMessage(
          { type: 'RESII_EXT_PAIRED', success: !!res?.success },
          window.location.origin
        );
      }
    );
  }
});

window.addEventListener('resii-auth-ready', () => {
  pairingRequested = false;
  requestPairingIfNeeded();
});

requestPairingIfNeeded();
