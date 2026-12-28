// Over HTTPS only: a browser drops a Secure cookie set over plain HTTP
function secure(): string {
  return location.protocol === 'https:' ? '; Secure' : ''
}

export function getCookie(name: string): string | null {
  const match = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`))
  const value = match?.[1]
  return value !== undefined ? decodeURIComponent(value) : null
}

export function setCookie(name: string, value: string, maxAge: number): void {
  document.cookie = `${name}=${encodeURIComponent(value)}; max-age=${maxAge}; path=/; SameSite=Strict${secure()}`
}

export function deleteCookie(name: string): void {
  document.cookie = `${name}=; max-age=0; path=/${secure()}`
}
