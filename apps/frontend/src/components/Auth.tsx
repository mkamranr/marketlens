import { QueryClient, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { ApiError, AUTH_REQUIRED, auth, ROLE_RANK, type Role, type User } from "../services/api";
import { Card, Loading } from "./ui";

const input = "w-full rounded-lg border border-ink-700 bg-ink-900 px-3 py-2 text-sm";
const primary = "rounded-lg bg-accent px-3 py-2 text-sm font-semibold text-white disabled:opacity-50";

interface AuthValue {
  user: User;
  can: (minimum: Role) => boolean;
  signOut: () => void;
}

const AuthContext = createContext<AuthValue | null>(null);

/** Switch the signed-in user. Drops other users' cached data but keeps the ["me"] query (and its observer) alive;
 *  qc.clear() would detach the observer so the page would not re-render until a reload. */
function setUser(qc: QueryClient, user: User | null) {
  qc.removeQueries({ predicate: (q) => q.queryKey[0] !== "me" });
  qc.setQueryData(["me"], user);
}

export function useAuth(): AuthValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth outside AuthProvider");
  return value;
}

/** Renders children only for a signed-in user; otherwise the sign-in page (or a forced password change). */
export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const me = useQuery({
    queryKey: ["me"],
    queryFn: () => auth.me().catch((e) => { if (e instanceof ApiError && e.status === 401) return null; throw e; }),
    retry: false,
    staleTime: 5 * 60_000,
  });

  useEffect(() => {
    const expired = () => { if (qc.getQueryData(["me"])) { setUser(qc, null); } };
    window.addEventListener(AUTH_REQUIRED, expired);
    return () => window.removeEventListener(AUTH_REQUIRED, expired);
  }, [qc]);

  if (me.isLoading) return <div className="pt-20"><Loading /></div>;
  if (me.error) return <p className="pt-20 text-center text-down">Cannot reach the server: {(me.error as Error).message}</p>;
  if (!me.data) return <SignIn />;
  if (me.data.must_change_password) {
    return (
      <Centered>
        <Card title="Choose a new password">
          <p className="mb-3 text-sm text-ink-300">Your password was set by an administrator. Choose your own to continue.</p>
          <ChangePasswordForm onDone={() => qc.invalidateQueries({ queryKey: ["me"] })} />
        </Card>
      </Centered>
    );
  }
  const value: AuthValue = {
    user: me.data,
    can: (minimum) => ROLE_RANK[me.data!.role] >= ROLE_RANK[minimum],
    signOut: () => { auth.logout().finally(() => { setUser(qc, null); }); },
  };
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

function Centered({ children }: { children: ReactNode }) {
  return <div className="flex min-h-full items-center justify-center bg-ink-900 p-6"><div className="w-full max-w-sm">{children}</div></div>;
}

function SignIn() {
  const qc = useQueryClient();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const login = useMutation({
    mutationFn: () => auth.login(email, password),
    onSuccess: (user) => { setUser(qc, user); },
  });
  return (
    <Centered>
      <div className="mb-6 flex items-center justify-center gap-2">
        <svg width="32" height="32" viewBox="0 0 32 32" aria-hidden>
          <path d="M5 26V17M12 26V12M19 26V15M26 26V7" stroke="#34d399" strokeWidth="3.2" strokeLinecap="round" />
        </svg>
        <span className="text-2xl font-bold tracking-tight">Market<span className="text-up">Lens</span></span>
      </div>
      <Card title="Sign in">
        <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); login.mutate(); }}>
          <label className="block text-sm">
            <span className="text-ink-300">Email</span>
            <input type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} className={input} />
          </label>
          <label className="block text-sm">
            <span className="text-ink-300">Password</span>
            <input type="password" autoComplete="current-password" required value={password}
              onChange={(e) => setPassword(e.target.value)} className={input} />
          </label>
          {login.error && <p role="alert" className="text-sm text-down">{(login.error as Error).message}</p>}
          <button className={`${primary} w-full`} disabled={login.isPending}>{login.isPending ? "Signing in…" : "Sign in"}</button>
        </form>
        <p className="mt-4 text-xs text-ink-400">Accounts are created by an administrator. Research and decision support only — not investment advice.</p>
      </Card>
    </Centered>
  );
}

export function ChangePasswordForm({ onDone }: { onDone: () => void }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const change = useMutation({ mutationFn: () => auth.changePassword(current, next), onSuccess: onDone });
  const mismatch = confirm.length > 0 && next !== confirm;
  return (
    <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); change.mutate(); }}>
      <input type="password" autoComplete="current-password" placeholder="Current password" aria-label="Current password"
        value={current} onChange={(e) => setCurrent(e.target.value)} className={input} required />
      <input type="password" autoComplete="new-password" placeholder="New password (at least 10 characters)" aria-label="New password"
        value={next} onChange={(e) => setNext(e.target.value)} className={input} minLength={10} required />
      <input type="password" autoComplete="new-password" placeholder="Repeat new password" aria-label="Repeat new password"
        value={confirm} onChange={(e) => setConfirm(e.target.value)} className={input} required />
      {mismatch && <p className="text-sm text-down">The passwords do not match.</p>}
      {change.error && <p role="alert" className="text-sm text-down">{(change.error as Error).message}</p>}
      <button className={primary} disabled={change.isPending || mismatch || next.length < 10}>Change password</button>
    </form>
  );
}
