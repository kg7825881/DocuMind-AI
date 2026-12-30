import type { RouteObject } from 'react-router'
import { AcceptLink } from '../features/account/AcceptLink.tsx'
import { AdminOnly, Broken, Layout, NotFound, SignedIn } from './Layout.tsx'

// Each area is downloaded when first opened. Most people never see the admin pages.
const chat = () => import('../features/chat/ChatPage.tsx').then((m) => ({ Component: m.ChatPage }))

export const routes: RouteObject[] = [
  {
    errorElement: <Broken />,
    hydrateFallbackElement: <p className="p-8">Loading…</p>,
    children: [
      { path: '/join', element: <AcceptLink purpose="join" /> },
      { path: '/reset', element: <AcceptLink purpose="reset" /> },
      {
        element: <SignedIn />,
        children: [
          {
            element: <Layout />,
            errorElement: <Broken />,
            children: [
              { path: '/', lazy: chat },
              { path: '/chat/:conversationId', lazy: chat },
              {
                path: '/documents',
                lazy: async () => ({
                  Component: (await import('../features/documents/DocumentsPage.tsx'))
                    .DocumentsPage,
                }),
              },
              {
                path: '/documents/:documentId',
                lazy: async () => ({
                  Component: (await import('../features/documents/DocumentPage.tsx')).DocumentPage,
                }),
              },
              {
                path: '/documents/:documentId/file',
                lazy: async () => ({
                  Component: (await import('../features/documents/FilePage.tsx')).FilePage,
                }),
              },
              {
                path: '/account',
                lazy: async () => ({
                  Component: (await import('../features/account/AccountPage.tsx')).AccountPage,
                }),
              },
              {
                element: <AdminOnly />,
                children: [
                  {
                    path: '/collections',
                    lazy: async () => ({
                      Component: (await import('../features/collections/CollectionsPage.tsx'))
                        .CollectionsPage,
                    }),
                  },
                  {
                    path: '/people',
                    lazy: async () => ({
                      Component: (await import('../features/people/PeoplePage.tsx')).PeoplePage,
                    }),
                  },
                  {
                    path: '/overview',
                    lazy: async () => ({
                      Component: (await import('../features/overview/OverviewPage.tsx'))
                        .OverviewPage,
                    }),
                  },
                  {
                    path: '/activity',
                    lazy: async () => ({
                      Component: (await import('../features/activity/ActivityPage.tsx'))
                        .ActivityPage,
                    }),
                  },
                ],
              },
              { path: '*', element: <NotFound /> },
            ],
          },
        ],
      },
    ],
  },
]
