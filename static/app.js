const authPanel = document.querySelector('#auth-panel');
const chatPanel = document.querySelector('#chat-panel');
const authError = document.querySelector('#auth-error');
const logoutButton = document.querySelector('#logout-button');
const messages = document.querySelector('#messages');
const chatForm = document.querySelector('#chat-form');
const chatInput = document.querySelector('#chat-input');
const trace = document.querySelector('#tool-trace');
const cartItems = document.querySelector('#cart-items');
const cartTotal = document.querySelector('#cart-total');
const cartEmpty = document.querySelector('#cart-empty');
const profileEditor = document.querySelector('#profile-editor');
const profileDiet = document.querySelector('#profile-diet');
const profileEditError = document.querySelector('#profile-edit-error');
const profileAllergens = document.querySelector('#profile-allergens');
const profileBudget = document.querySelector('#profile-budget');
const profileCity = document.querySelector('#profile-city');
const profileAddress = document.querySelector('#profile-address');
const orderMessage = document.querySelector('#order-action-message');
let conversationId = null;
let previewPending = false;
let sending = false;
let savedProfile = null;

const themeToggle = document.querySelector('#theme-toggle');
function applyTheme(theme) {
  const dark = theme === 'dark';
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  themeToggle.innerHTML = dark ? '☀<span>Light mode</span>' : '☾<span>Dark mode</span>';
  const label = dark ? 'Switch to light mode' : 'Switch to dark mode';
  themeToggle.setAttribute('aria-label', label);
  themeToggle.title = label;
  document.querySelector('meta[name="theme-color"]').content = dark ? '#0c1311' : '#fbf7ee';
}
let initialTheme = 'light';
try {
  initialTheme = localStorage.getItem('twiggy-theme')
    || (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
} catch { /* Use the light theme when storage is unavailable. */ }
applyTheme(initialTheme);
themeToggle.addEventListener('click', () => {
  const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  applyTheme(next);
  try { localStorage.setItem('twiggy-theme', next); } catch { /* Theme still changes for this visit. */ }
});

function resetPreview() {
  previewPending = false;
  document.querySelector('#confirm-order-button').classList.add('hidden');
}

function errorText(payload) {
  const detail = payload?.detail;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail) && detail[0]?.msg) return detail[0].msg.replace(/^Value error, /, '');
  if (detail?.message) return detail.message;
  return 'Something went wrong. Please try again.';
}

async function request(path, options = {}) {
  const response = await fetch(path, {
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(errorText(payload));
  return payload;
}

async function refreshCart() {
  try {
    const cart = await request('/api/cart');
    const items = cart.items || [];
    cartItems.replaceChildren(...items.map((item) => {
      const row = document.createElement('li');
      row.className = 'cart-item';
      const label = document.createElement('span');
      label.textContent = `${item.quantity} × ${item.name} · ₹${item.line_total}`;
      const remove = document.createElement('button');
      remove.className = 'cart-remove-button';
      remove.type = 'button';
      remove.textContent = 'Remove';
      remove.setAttribute('aria-label', `Remove ${item.name} from cart`);
      remove.addEventListener('click', async () => {
        remove.disabled = true;
        try {
          await request(`/api/cart/items/${encodeURIComponent(item.dish_id)}`, { method: 'DELETE' });
          resetPreview();
          await refreshCart();
        } catch (error) {
          cartEmpty.textContent = error.message;
          cartEmpty.classList.remove('hidden');
        } finally {
          remove.disabled = false;
        }
      });
      row.append(label, remove);
      return row;
    }));
    cartTotal.textContent = `₹${cart.total || 0}`;
    cartEmpty.textContent = 'Your cart is empty. Ask Genie to add a dish.';
    cartEmpty.classList.toggle('hidden', items.length > 0);
  } catch {
    cartItems.replaceChildren();
    cartTotal.textContent = 'Unavailable';
    cartEmpty.textContent = 'Could not load your cart. Try refreshing the page.';
    cartEmpty.classList.remove('hidden');
  }
}

function showChat(profile) {
  savedProfile = profile;
  authPanel.classList.add('hidden');
  chatPanel.classList.remove('hidden');
  logoutButton.classList.remove('hidden');
  document.querySelector('#profile-summary').textContent = `${profile.diet} · ${profile.city} · ₹${profile.budget} usual budget`;
  profileDiet.value = profile.diet;
  profileAllergens.value = (profile.allergens || []).join(', ');
  profileBudget.value = profile.budget;
  profileCity.value = profile.city;
  profileAddress.value = profile.address || '';
  document.querySelector('#profile-latitude').value = profile.latitude ?? '';
  document.querySelector('#profile-longitude').value = profile.longitude ?? '';
  refreshCart();
  chatInput.focus();
}

document.querySelector('#edit-diet-button').addEventListener('click', () => {
  profileEditError.textContent = '';
  profileEditor.classList.toggle('hidden');
});

profileEditor.addEventListener('submit', async (event) => {
  event.preventDefault();
  profileEditError.textContent = '';
  const button = document.querySelector('#save-diet-button');
  const moved = (profileCity.value.trim() !== savedProfile.city)
    || (savedProfile.address && profileAddress.value.trim() !== savedProfile.address);
  const sameCoordinates = savedProfile.latitude != null
    && Number(document.querySelector('#profile-latitude').value) === savedProfile.latitude
    && Number(document.querySelector('#profile-longitude').value) === savedProfile.longitude;
  if (moved && sameCoordinates) {
    profileEditError.textContent = 'You changed your address or city. Update latitude and longitude too, so the delivery time stays correct.';
    return;
  }
  button.disabled = true;
  try {
    const profile = await request('/api/profile', {
      method: 'PATCH',
      body: JSON.stringify({
        diet: profileDiet.value,
        allergens: profileAllergens.value.split(',').map((value) => value.trim()).filter(Boolean),
        budget: Number(profileBudget.value), city: profileCity.value.trim(), address: profileAddress.value.trim() || null,
        latitude: document.querySelector('#profile-latitude').value === '' ? null : Number(document.querySelector('#profile-latitude').value),
        longitude: document.querySelector('#profile-longitude').value === '' ? null : Number(document.querySelector('#profile-longitude').value),
      }),
    });
    profileEditor.classList.add('hidden');
    resetPreview();
    showChat(profile);
  } catch (error) {
    profileEditError.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

function addMessage(role, content) {
  const row = document.createElement('div');
  row.className = `message-row ${role === 'user' ? 'user-message' : 'genie-message'}`;
  const avatar = document.createElement('div');
  avatar.className = 'message-avatar';
  avatar.textContent = role === 'user' ? '☺' : '✳';
  const bubble = document.createElement('div');
  bubble.className = 'bubble';
  const lines = String(content).split('\n');
  let list = null;
  for (const line of lines) {
    const bullet = /^\s*[-*]\s+(.+)$/.exec(line);
    if (bullet) {
      if (!list) {
        list = document.createElement('ul');
        bubble.append(list);
      }
      const item = document.createElement('li');
      appendSafeInline(item, bullet[1]);
      list.append(item);
      continue;
    }
    list = null;
    if (line) {
      const paragraph = document.createElement('p');
      appendSafeInline(paragraph, line);
      bubble.append(paragraph);
    } else {
      bubble.append(document.createElement('br'));
    }
  }
  row.append(avatar, bubble);
  messages.append(row);
  messages.scrollTop = messages.scrollHeight;
}

function appendSafeInline(container, value) {
  const parts = String(value).split(/(\*\*[^*]+\*\*)/g);
  for (const part of parts) {
    if (part.startsWith('**') && part.endsWith('**')) {
      const strong = document.createElement('strong');
      strong.textContent = part.slice(2, -2);
      container.append(strong);
    } else {
      container.append(document.createTextNode(part));
    }
  }
}

function addWorkingMessage(content) {
  const row = document.createElement('div');
  row.className = 'message-row genie-message working-message';
  row.setAttribute('role', 'status');
  row.setAttribute('aria-live', 'polite');
  const avatar = document.createElement('div');
  avatar.className = 'message-avatar working-avatar';
  avatar.textContent = '✳';
  const bubble = document.createElement('div');
  bubble.className = 'bubble working-bubble';
  const label = document.createElement('span');
  label.textContent = content;
  const dots = document.createElement('span');
  dots.className = 'working-dots';
  dots.setAttribute('aria-hidden', 'true');
  dots.textContent = '•••';
  bubble.append(label, dots);
  row.append(avatar, bubble);
  messages.append(row);
  messages.scrollTop = messages.scrollHeight;
  return row;
}

function setAuthMode(mode) {
  const createAccount = mode === 'signup';
  document.querySelector('#signup-form').classList.toggle('hidden', !createAccount);
  document.querySelector('#login-form').classList.toggle('hidden', createAccount);
  document.querySelector('#signup-tab').classList.toggle('active', createAccount);
  document.querySelector('#login-tab').classList.toggle('active', !createAccount);
  authError.textContent = '';
}

document.querySelector('#signup-tab').addEventListener('click', () => setAuthMode('signup'));
document.querySelector('#login-tab').addEventListener('click', () => setAuthMode('login'));

document.querySelector('#signup-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  authError.textContent = '';
  const form = new FormData(event.currentTarget);
  const numberOrNull = (name) => form.get(name) === '' ? null : Number(form.get(name));
  const payload = {
    email: String(form.get('email')).trim(),
    password: String(form.get('password')),
    city: String(form.get('city')),
    diet: String(form.get('diet')),
    allergens: form.getAll('allergens').map(String),
    budget: Number(form.get('budget')),
    address: String(form.get('address')).trim() || null,
    latitude: numberOrNull('latitude'),
    longitude: numberOrNull('longitude'),
  };
  try {
    const result = await request('/api/auth/signup', { method: 'POST', body: JSON.stringify(payload) });
    showChat(result.user);
  } catch (error) {
    authError.textContent = error.message;
  }
});

document.querySelector('#login-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  authError.textContent = '';
  const form = new FormData(event.currentTarget);
  try {
    await request('/api/auth/login', { method: 'POST', body: JSON.stringify({ email: String(form.get('email')).trim(), password: String(form.get('password')) }) });
    const profile = await request('/api/profile');
    showChat(profile);
  } catch (error) {
    authError.textContent = error.message;
  }
});

document.querySelector('#location-button').addEventListener('click', () => {
  const button = document.querySelector('#location-button');
  if (!navigator.geolocation) {
    authError.textContent = 'This browser does not provide location. You can enter coordinates manually.';
    return;
  }
  button.disabled = true;
  button.textContent = 'Finding location…';
  navigator.geolocation.getCurrentPosition((position) => {
    document.querySelector('[name="latitude"]').value = position.coords.latitude.toFixed(6);
    document.querySelector('[name="longitude"]').value = position.coords.longitude.toFixed(6);
    button.disabled = false;
    button.textContent = 'Location added ✓';
  }, () => {
    authError.textContent = 'Location was not available. Enter latitude and longitude manually.';
    button.disabled = false;
    button.textContent = 'Use device location';
  }, { enableHighAccuracy: false, timeout: 10000 });
});

chatForm.addEventListener('submit', async (event) => {
  event.preventDefault();
  const text = chatInput.value.trim();
  if (!text || sending) return;
  sending = true;
  addMessage('user', text);
  chatInput.value = '';
  trace.classList.add('hidden');
  chatPanel.classList.add('loading');
  const foodRequest = /\b(order|find|search|food|dish|meal|restaurant|recommend|menu|hungry|craving)\b/i.test(text);
  const workingMessage = addWorkingMessage(foodRequest ? 'Finding your best match' : 'Genie is working on it');
  try {
    const result = await request('/api/chat', {
      method: 'POST',
      body: JSON.stringify({ message: text, conversation_id: conversationId }),
    });
    conversationId = result.conversation_id;
    workingMessage.remove();
    addMessage('assistant', result.message);
    previewPending = !result.order_placed && /cart preview:/i.test(result.message);
    previewPending = previewPending || (!result.order_placed && /reply yes once more/i.test(result.message));
    const confirmButton = document.querySelector('#confirm-order-button');
    confirmButton.classList.toggle('hidden', !previewPending);
    confirmButton.textContent = /reply yes once more/i.test(result.message) ? 'Approve total & place' : 'Confirm preview';
    if (result.order_id) document.querySelector('#order-id-input').value = result.order_id;
    if (result.tool_calls?.length) {
      trace.replaceChildren();
      const label = document.createElement('span');
      label.textContent = 'Tools used: ';
      trace.append(label);
      for (const name of result.tool_calls) {
        const chip = document.createElement('span');
        chip.className = 'trace-chip';
        chip.textContent = name;
        trace.append(chip);
      }
      trace.classList.remove('hidden');
    }
  } catch (error) {
    workingMessage.remove();
    addMessage('assistant', error.message);
  } finally {
    await refreshCart();
    chatPanel.classList.remove('loading');
    sending = false;
    chatInput.focus();
  }
});

document.querySelector('#confirm-order-button').addEventListener('click', () => {
  if (!previewPending) return;
  chatInput.value = 'yes';
  chatForm.requestSubmit();
});

document.querySelector('#clear-cart-button').addEventListener('click', async () => {
  orderMessage.textContent = '';
  try { await request('/api/cart', { method: 'DELETE' }); resetPreview(); await refreshCart(); orderMessage.textContent = 'Cart and one-off request limits cleared. Saved profile rules still apply.'; }
  catch (error) { orderMessage.textContent = error.message; }
});

document.querySelector('#track-order-button').addEventListener('click', async () => {
  const id = document.querySelector('#order-id-input').value.trim();
  if (!id) { orderMessage.textContent = 'Enter an order ID first.'; return; }
  try { const order = await request(`/api/orders/${encodeURIComponent(id)}`); orderMessage.textContent = `Order status: ${order.status}`; }
  catch (error) { orderMessage.textContent = error.message; }
});

document.querySelector('#cancel-order-button').addEventListener('click', async () => {
  const id = document.querySelector('#order-id-input').value.trim();
  if (!id) { orderMessage.textContent = 'Enter an order ID first.'; return; }
  try { const order = await request(`/api/orders/${encodeURIComponent(id)}/cancel`, { method: 'POST' }); orderMessage.textContent = `Order status: ${order.status}`; }
  catch (error) { orderMessage.textContent = error.message; }
});

chatInput.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && !event.shiftKey) {
    event.preventDefault();
    chatForm.requestSubmit();
  }
});

logoutButton.addEventListener('click', async () => {
  await request('/api/auth/logout', { method: 'POST', body: '{}' }).catch(() => {});
  location.reload();
});

request('/api/profile').then(showChat).catch(() => {});

