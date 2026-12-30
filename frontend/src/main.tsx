import { QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createBrowserRouter, RouterProvider } from 'react-router'
import { onSessionEnd, resume } from './api/session.ts'
import { queryClient } from './app/queries.ts'
import { routes } from './app/routes.tsx'
import { forgetAnswers } from './features/chat/answers.ts'
import './index.css'
import { ToastProvider } from './ui/toast.tsx'

const root = document.getElementById('root')
if (!root) throw new Error('Missing #root element')

// Nothing of one person's may remain for the next one at this computer.
onSessionEnd(() => {
  forgetAnswers()
  queryClient.clear()
})
void resume()

createRoot(root).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <RouterProvider router={createBrowserRouter(routes)} />
      </ToastProvider>
    </QueryClientProvider>
  </StrictMode>,
)
