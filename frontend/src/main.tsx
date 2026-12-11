import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import App from './App'
import { ApiError } from './api/client'
import { SessionGate } from './components/shell/SignIn'
import './styles/tokens.css'

const signedOut = (error: unknown) => error instanceof ApiError && error.status === 401

// A 401 means the session ended: check it again, and the sign-in screen takes over
const onError = (error: unknown) => {
  if (signedOut(error)) void queryClient.invalidateQueries({ queryKey: ['session'] })
}

const queryClient: QueryClient = new QueryClient({
  queryCache: new QueryCache({ onError }),
  mutationCache: new MutationCache({ onError }),
  defaultOptions: {
    queries: { refetchOnWindowFocus: false, retry: (failures, error) => failures < 1 && !signedOut(error), staleTime: 5_000 },
  },
})

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <SessionGate>
        <BrowserRouter>
          <App />
        </BrowserRouter>
      </SessionGate>
    </QueryClientProvider>
  </StrictMode>,
)
