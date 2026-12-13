import { type FormEvent, type ReactNode, useEffect, useState } from 'react'
import { useSession, useSignIn } from '../../api/hooks'
import { Spinner } from '../ui'

/** Shows the sign-in screen while the server asks for an access code and this browser has no session. */
export function SessionGate({ children }: { children: ReactNode }) {
  const { data, isPending } = useSession()
  if (isPending) return null
  if (data?.required && !data.signed_in) return <SignIn />
  return children
}

function SignIn() {
  const [code, setCode] = useState('')
  const signIn = useSignIn()
  useEffect(() => { document.title = 'Sign in · Thetis' }, [])

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (code.trim()) signIn.mutate(code)
  }

  const error = signIn.error?.message

  return (
    <main className="flex min-h-screen items-center justify-center bg-canvas px-4 py-10">
      <form
        onSubmit={submit}
        className="flex w-full max-w-[360px] flex-col gap-5 rounded-panel border border-line bg-panel p-6 shadow-panel"
        aria-labelledby="sign-in-title"
      >
        <div className="flex items-center gap-2.5">
          <span className="grid h-7 w-7 flex-none place-items-center rounded-control bg-brand">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#fff" strokeWidth="2" aria-hidden="true">
              <circle cx="12" cy="12" r="8" /><circle cx="12" cy="12" r="3" />
            </svg>
          </span>
          <span className="text-[13px] font-semibold">Thetis</span>
        </div>

        <div className="flex flex-col gap-1.5">
          <h1 id="sign-in-title" className="text-[15px] font-semibold">Sign in</h1>
          <p className="m-0 text-[13px] leading-normal text-ink-3">Enter the access code your hatchery was given.</p>
        </div>

        <label className="flex flex-col gap-1.5 text-xs font-medium text-ink-3">
          Access code
          <input
            type="password"
            className="field font-normal max-[660px]:!h-11"
            autoComplete="current-password"
            autoFocus
            required
            value={code}
            aria-invalid={error ? true : undefined}
            aria-describedby={error ? 'sign-in-error' : undefined}
            onChange={(event) => setCode(event.target.value)}
          />
        </label>

        {error && <p id="sign-in-error" role="alert" className="m-0 text-[13px] leading-normal text-critical-text">{error}</p>}

        <button type="submit" className="solid w-full" disabled={signIn.isPending || !code.trim()} aria-busy={signIn.isPending}>
          {signIn.isPending && <Spinner light />}
          Sign in
        </button>
      </form>
    </main>
  )
}
