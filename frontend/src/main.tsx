import React from "react"
import ReactDOM from "react-dom/client"
import "./index.css"

import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import AuthGate from "@/auth/AuthGate"
import { retryDelayMs, shouldRetry } from "@/lib/readFailure"

const queryClient = new QueryClient({
  defaultOptions: {
    // One retry for a request that never landed; none for a refusal or a table the server cannot
    // read. Those are stable answers, and repeating them is how eighteen requests left a screen
    // in thirty seconds while the card said "could not connect".
    queries: {
      retry: shouldRetry,
      // The wait the API asked for, not a backoff of our own.
      retryDelay: (_failureCount: number, error: unknown) => retryDelayMs(error),
      // A read that has already failed is not refetched because a window came back into focus:
      // the retry it was promised is the only thing that comes next.
      refetchOnWindowFocus: (query) => query.state.status !== "error",
      // Nor because a card mounted: four cards on one failed read is four mounts, and a mount
      // that fetches is the loop again wearing a different hat. The promised retry is the next
      // request; a person pressing the button is the one after that.
      // Mounting never starts a request on its own: the reads poll on their own intervals, the
      // retry engine keeps the one attempt the API promised, and a person presses the button.
      // Anything else is a second fetch behind the first, which also burns the retry.
      refetchOnMount: false,
      // And a query that failed is not retried again just because something mounted on it.
      retryOnMount: false,
    },
  },
})

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <AuthGate />
    </QueryClientProvider>
  </React.StrictMode>,
)
