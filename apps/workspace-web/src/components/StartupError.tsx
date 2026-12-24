import { Body1, Button, FluentProvider, Title2, webLightTheme } from "@fluentui/react-components";

/** Shown when the workspace cannot start: the API is away, or sign-in was refused. */
export function StartupError({ error }: { error: unknown }) {
  return (
    <FluentProvider theme={webLightTheme}>
      <main style={{ display: "grid", gap: 12, justifyItems: "start", padding: 32 }} role="alert">
        <Title2 as="h1">The workspace could not start</Title2>
        <Body1>{error instanceof Error ? error.message : "Sign-in failed."}</Body1>
        <Button onClick={() => window.location.assign("/")}>Try again</Button>
      </main>
    </FluentProvider>
  );
}
