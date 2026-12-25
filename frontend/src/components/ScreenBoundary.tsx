import { Component, type ErrorInfo, type ReactNode } from "react"
import { ErrorPanel } from "@/components/Feedback"

/**
 * The last line of defence for a tab.
 *
 * A failed request is handled where it happens. This catches the other case: a screen that
 * throws while rendering - a field the API stopped sending, a bad index - which used to unmount
 * the whole console and leave a blank page under a sidebar. A render that throws is one broken
 * screen, and it says so in place of itself while the rest of the console stays usable.
 *
 * The parent keys this by tab, so navigating away clears the fault instead of carrying it to a
 * screen that never had it.
 */
export default class ScreenBoundary extends Component<
  { name: string; children: ReactNode },
  { error: unknown }
> {
  state: { error: unknown } = { error: null }

  static getDerivedStateFromError(error: unknown) {
    return { error }
  }

  componentDidCatch(error: unknown, info: ErrorInfo) {
    // Nothing to report upward: the console has no error sink, and a console.log here would be
    // the only record anyone has of a render fault. Keep it, with the screen's own name.
    console.error(`screen failed to render: ${this.props.name}`, error, info.componentStack)
  }

  render() {
    if (this.state.error)
      return (
        <div className="panel">
          <ErrorPanel
            title="تعذّر عرض هذه الشاشة"
            error={this.state.error}
            description="بقية الشاشات تعمل. أعد المحاولة، وإن تكرر فحدّث الصفحة وأبلغ مسؤول النظام بهذه الشاشة."
            retry={() => this.setState({ error: null })}
          />
        </div>
      )
    return this.props.children
  }
}
