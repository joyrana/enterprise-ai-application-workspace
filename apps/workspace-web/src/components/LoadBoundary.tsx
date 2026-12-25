import { Button, MessageBar, MessageBarActions, MessageBarBody, Spinner } from "@fluentui/react-components";
import { Component, Suspense, type ReactNode } from "react";

/**
 * Waits for parts of the app that load on demand. After an upgrade, a page that was already open can
 * ask for a file that no longer exists; that and any other page error offers a reload.
 */
export class LoadBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  override state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  override render() {
    if (!this.state.failed) {
      return <Suspense fallback={<Spinner label="Loading" />}>{this.props.children}</Suspense>;
    }
    return (
      <MessageBar intent="error" role="alert" layout="multiline">
        <MessageBarBody>
          This page could not be shown. The workspace may have been updated since you opened it.
        </MessageBarBody>
        <MessageBarActions>
          <Button onClick={() => window.location.reload()}>Reload</Button>
        </MessageBarActions>
      </MessageBar>
    );
  }
}
