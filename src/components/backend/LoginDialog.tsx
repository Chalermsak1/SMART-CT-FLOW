import { KeyRound, LogIn, MonitorPlay, ServerCrash } from "lucide-react";
import { useState } from "react";
import type { FormEvent } from "react";
import { ApiError } from "../../api/client";
import { useBackend } from "../../hooks/useBackend";
import { useT } from "../../i18n";
import { CLINICAL } from "../../lib/build";
import { cn } from "../../lib/format";
import { Button, Modal } from "../layout/primitives";

const DEMO_ACCOUNTS: { username: string; role: string; can: string }[] = [
  {
    username: "radtech",
    role: "Radiologic technologist",
    can: "Operate queue, approve schedules, control simulation",
  },
  {
    username: "radiologist",
    role: "Radiologist",
    can: "Set priorities, approve emergency routing",
  },
  {
    username: "er.staff",
    role: "ER staff",
    can: "Raise emergencies (approval by radiology)",
  },
  {
    username: "coordinator.b",
    role: "Transfer coordinator",
    can: "Accept inter-hospital transfers",
  },
  {
    username: "analyst",
    role: "Analyst",
    can: "Pseudonymised analytics, shadow mode",
  },
  {
    username: "admin",
    role: "Administrator",
    can: "Everything, including users and audit",
  },
];

export function LoginDialog() {
  const be = useBackend();
  const { t: T } = useT();
  const [username, setUsername] = useState("radtech");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const open = be.mode === "login";

  const submit = async (e?: FormEvent) => {
    e?.preventDefault();
    if (!username || !password) {
      setErr("Enter a username and password.");
      return;
    }
    setBusy(true);
    setErr(null);
    try {
      await be.login(username.trim(), password);
      setPassword("");
    } catch (x) {
      setErr(
        x instanceof ApiError
          ? x.status === 429
            ? "Too many attempts — wait a minute and try again."
            : x.status === 0
              ? x.message
              : "Invalid username or password."
          : "Sign-in failed.",
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={be.useDemo}
      title={
        <div className="flex items-center gap-3">
          <span className="grid h-10 w-10 place-items-center rounded-2xl bg-gradient-to-br from-primary to-teal text-white">
            <KeyRound className="h-5 w-5" aria-hidden />
          </span>
          <div>
            <div className="text-[17px] font-semibold tracking-[-0.01em] text-ink">
              {T("login.title")}
            </div>
            <div className="text-[12.5px] text-muted">
              {T("login.subtitle")}
            </div>
          </div>
        </div>
      }
      footer={
        <>
          {!CLINICAL && (
            <Button
              variant="ghost"
              icon={MonitorPlay}
              onClick={be.useDemo}
              className="mr-auto"
            >
              {T("login.demo")}
            </Button>
          )}
          <Button
            variant="primary"
            icon={LogIn}
            onClick={() => void submit()}
            disabled={busy}
          >
            {busy ? T("login.signingIn") : T("login.signIn")}
          </Button>
        </>
      }
    >
      <form className="space-y-4" onSubmit={(e) => void submit(e)}>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block">
            <span className="text-[12px] font-medium text-muted">
              {T("login.username")}
            </span>
            <input
              data-autofocus
              autoComplete="username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className="mt-1 h-10 w-full rounded-[10px] bg-canvas px-3 text-[14px] text-ink ring-1 ring-inset ring-black/[0.08] outline-none focus:ring-2 focus:ring-primary/50"
            />
          </label>
          <label className="block">
            <span className="text-[12px] font-medium text-muted">
              {T("login.password")}
            </span>
            <input
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="mt-1 h-10 w-full rounded-[10px] bg-canvas px-3 text-[14px] text-ink ring-1 ring-inset ring-black/[0.08] outline-none focus:ring-2 focus:ring-primary/50"
            />
          </label>
        </div>
        {err && (
          <p
            role="alert"
            className="flex items-center gap-2 rounded-xl bg-red-50 px-3 py-2 text-[12.5px] font-medium text-red-800"
          >
            <ServerCrash className="h-4 w-4 shrink-0" aria-hidden />
            {err}
          </p>
        )}
        <button type="submit" className="hidden" aria-hidden tabIndex={-1} />
        {!CLINICAL && (
          <div>
            <div className="eyebrow">{T("login.demoAccounts")}</div>
            <ul className="mt-2 grid gap-1.5 sm:grid-cols-2">
              {DEMO_ACCOUNTS.map((a) => (
                <li key={a.username}>
                  <button
                    type="button"
                    onClick={() => setUsername(a.username)}
                    className={cn(
                      "w-full rounded-xl px-3 py-2 text-left ring-1 ring-inset transition-colors",
                      username === a.username
                        ? "bg-primary/[0.06] ring-primary/40"
                        : "bg-white ring-black/[0.07] hover:bg-canvas",
                    )}
                  >
                    <div className="flex items-baseline justify-between gap-2">
                      <span className="font-mono text-[12.5px] font-semibold text-ink">
                        {a.username}
                      </span>
                      <span className="text-[11px] text-muted">{a.role}</span>
                    </div>
                    <div className="mt-0.5 truncate text-[11px] text-subtle">
                      {a.can}
                    </div>
                  </button>
                </li>
              ))}
            </ul>
            <p className="mt-2 text-[11.5px] leading-relaxed text-subtle">
              Demo accounts share the password configured in{" "}
              <span className="font-mono">SMARTCT_DEMO_PASSWORD</span> (see
              README). All patients are synthetic and pseudonymised. This
              prototype is not a clinically validated medical device.
            </p>
          </div>
        )}
      </form>
    </Modal>
  );
}
