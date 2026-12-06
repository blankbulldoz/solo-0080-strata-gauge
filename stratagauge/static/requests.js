export async function call(path, body) {
  const options = body === undefined ? undefined : {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: typeof body === 'string' ? body : JSON.stringify(body),
  };
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.message || '请求失败。');
  return result;
}

export function note(target, message, error = false) {
  target.classList.toggle('error', error);
  target.textContent = message;
}
