import { ServiceStatus } from '../features/status/ServiceStatus.tsx'

export function App() {
  return (
    <div className="min-h-dvh bg-white text-slate-900 dark:bg-slate-950 dark:text-slate-100">
      <header className="border-b border-slate-200 px-6 py-4 dark:border-slate-800">
        <span className="font-semibold">DocuMind AI</span>
      </header>
      <main className="mx-auto max-w-xl px-6 py-16">
        <h1 className="text-2xl font-semibold">Foundation build</h1>
        <p className="mt-2 text-slate-600 dark:text-slate-400">
          Sign-in and permissions work through the API, but have no screens yet. This page shows
          whether the service is running.
        </p>
        <ServiceStatus />
      </main>
    </div>
  )
}
