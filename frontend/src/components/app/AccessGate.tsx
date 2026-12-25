import { KeyRound } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { exchangeAccessFragment, useUnauthorized, type LoginResult } from "@/api/access";
import { Button } from "@/components/ui/button";

const COMMAND = "docker compose exec api python -m jhp.access_main";

function LoginRequired({ result }: { result: LoginResult }) {
  return (
    <main id="main" className="mx-auto flex min-h-screen max-w-xl flex-col justify-center gap-4 p-6">
      <KeyRound className="size-6 text-accent" aria-hidden />
      <h1 className="text-2xl/8 font-medium">Open the login link</h1>
      {result === "rejected" ? <p role="alert" className="text-danger">That link was not accepted. It may be old or copied incompletely.</p> : null}
      {result === "error" ? <p role="alert" className="text-danger">The app could not be reached. Check that it is running.</p> : null}
      <p className="text-text-secondary">This app only opens from its own login link, so other programs and web pages on this computer cannot read your data. Print a fresh link with this command, then open it in this browser.</p>
      <pre className="overflow-x-auto rounded-control bg-surface-2 p-3 font-mono text-dense">{COMMAND}</pre>
      <div><Button onClick={() => window.location.reload()}>I opened the link, try again</Button></div>
    </main>
  );
}

/**
 * Exchanges a `#access=` login fragment before anything renders (also when one arrives later), and shows the login screen on 401.
 * The router is created only after the exchange, so it never reads the token as a page.
 */
export function AccessGate({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(() => !window.location.hash.includes("access="));
  const [result, setResult] = useState<LoginResult>("none");
  const unauthorized = useUnauthorized();

  useEffect(() => {
    if (ready) return;
    void exchangeAccessFragment().then((r) => {
      setResult(r);
      setReady(true);
    });
  }, [ready]);

  // A login link opened in a tab where the app already runs only changes the fragment: the page is not loaded again.
  useEffect(() => {
    const onHashChange = () => {
      if (window.location.hash.includes("access=")) setReady(false);
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  if (!ready) return <p role="status" className="p-6 text-text-muted">Signing in</p>;
  if (unauthorized || result === "rejected" || result === "error") return <LoginRequired result={result} />;
  return <>{children}</>;
}
