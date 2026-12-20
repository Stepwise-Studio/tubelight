export type Server = { origin: string; id: string; authUrl: string; publicKey: string; oidc?: { clientId: string; scope: string } }

function origin(value: string) {
  let url: URL
  try { url = new URL(value.trim()) } catch { throw new Error('Enter the full server address, including https://.') }
  if (url.protocol !== 'https:' || url.username || url.password || url.search || url.hash || url.pathname !== '/') {
    throw new Error('Use an HTTPS address without a path, password or query.')
  }
  return url.origin
}

export async function discover(address: string): Promise<Server> {
  const base = origin(address)
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 8000)
  let info
  try {
    const response = await fetch(base + '/v1/instance', {
      signal: controller.signal, redirect: 'error', credentials: 'omit',
    })
    if (!response.ok || response.redirected) throw new Error()
    info = await response.json()
  } catch {
    throw new Error('Couldn’t reach Tubelight. Check the address and your connection.')
  } finally { clearTimeout(timer) }
  if (!Array.isArray(info?.api_versions) || !info.api_versions.includes(1)) {
    throw new Error('This server needs a different app version. Check for an update.')
  }
  if (typeof info.instance_id !== 'string' || !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(info.instance_id)) {
    throw new Error('Ask the server owner to configure an installation ID.')
  }
  if (info.auth?.mode === 'introspection' && info.auth.client_id) {
    const { issuer, client_id: clientId, scope } = info.auth
    if (typeof issuer !== 'string' || typeof clientId !== 'string' || !/^[A-Za-z0-9._-]{1,128}$/.test(clientId)
      || scope !== 'openid tubelight') throw new Error('Check the server’s mobile sign-in settings.')
    const url = new URL(issuer)
    if (url.protocol !== 'https:' || url.username || url.password || url.search || url.hash || issuer !== url.href.replace(/\/$/, '')) {
      throw new Error('Sign-in requires an HTTPS issuer without credentials, query or fragment.')
    }
    return { origin: base, id: info.instance_id, authUrl: issuer, publicKey: '', oidc: { clientId, scope } }
  }
  if (info.auth?.mode !== 'supabase' || typeof info.auth.url !== 'string' ||
      typeof info.auth.public_key !== 'string' || !info.auth.public_key || info.auth.public_key.length > 1400) {
    throw new Error('This server’s sign-in method isn’t available in this app yet.')
  }
  return { origin: base, id: info.instance_id, authUrl: origin(info.auth.url), publicKey: info.auth.public_key }
}
