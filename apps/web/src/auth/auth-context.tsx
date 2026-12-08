import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useQueryClient } from "@tanstack/react-query";

import { authApi, type AuthenticatedUser } from "@/api/auth";
import { getAccessToken, registerUnauthorizedHandler, setAccessToken } from "@/api/client";

export type { AuthenticatedUser } from "@/api/auth";

interface AuthContextValue {
  user: AuthenticatedUser | null;
  isLoading: boolean;
  signIn: (email: string, password: string) => Promise<void>;
  signOut: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);
const MAX_TIMEOUT_DELAY = 2_147_483_647;

function expirationDeadline(expiresIn: unknown): number {
  if (typeof expiresIn !== "number" || !Number.isFinite(expiresIn) || expiresIn <= 0) {
    throw new Error("The sign-in response contains an invalid token lifetime.");
  }

  const deadline = Date.now() + expiresIn * 1000;
  if (!Number.isFinite(deadline) || deadline <= Date.now()) {
    throw new Error("The sign-in response contains an invalid token lifetime.");
  }
  return deadline;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [user, setUser] = useState<AuthenticatedUser | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [expiresAt, setExpiresAt] = useState<number | null>(null);
  const sessionGenerationRef = useRef(0);

  const clearSession = useCallback(() => {
    sessionGenerationRef.current += 1;
    setAccessToken(null);
    setUser(null);
    setExpiresAt(null);
    setIsLoading(false);
    queryClient.clear();
  }, [queryClient]);

  useEffect(() => {
    registerUnauthorizedHandler(clearSession);
    return () => {
      registerUnauthorizedHandler(null);
      sessionGenerationRef.current += 1;
      setAccessToken(null);
      queryClient.clear();
    };
  }, [clearSession, queryClient]);

  useEffect(() => {
    let isMounted = true;
    const sessionGeneration = sessionGenerationRef.current;
    const token = getAccessToken();
    if (!token) {
      setIsLoading(false);
      return () => {
        isMounted = false;
      };
    }

    authApi.me()
      .then((authenticatedUser) => {
        if (isMounted && sessionGenerationRef.current === sessionGeneration) {
          setUser(authenticatedUser);
        }
      })
      .catch(() => {
        if (isMounted && sessionGenerationRef.current === sessionGeneration) {
          clearSession();
        }
      })
      .finally(() => {
        if (isMounted && sessionGenerationRef.current === sessionGeneration) {
          setIsLoading(false);
        }
      });

    return () => {
      isMounted = false;
    };
  }, [clearSession]);

  useEffect(() => {
    const tokenExpiresAt = expiresAt;
    if (tokenExpiresAt === null) {
      return;
    }

    const sessionGeneration = sessionGenerationRef.current;
    const deadline: number = tokenExpiresAt;
    let timer: number | null = null;

    function expireWhenDue(expirationDeadline: number) {
      if (sessionGenerationRef.current !== sessionGeneration) {
        return;
      }

      const remaining = expirationDeadline - Date.now();
      if (remaining <= 0) {
        clearSession();
        return;
      }

      timer = window.setTimeout(
        () => expireWhenDue(expirationDeadline),
        Math.min(remaining, MAX_TIMEOUT_DELAY),
      );
    }

    expireWhenDue(deadline);
    return () => {
      if (timer !== null) {
        window.clearTimeout(timer);
      }
    };
  }, [clearSession, expiresAt]);

  const signIn = useCallback(async (email: string, password: string): Promise<void> => {
    clearSession();
    const signInGeneration = sessionGenerationRef.current;
    setIsLoading(true);
    try {
      const tokenResponse = await authApi.login({ email, password });
      if (sessionGenerationRef.current !== signInGeneration) {
        throw new Error("The sign-in attempt was superseded by another session.");
      }

      const tokenExpiresAt = expirationDeadline(tokenResponse.expires_in);
      if (typeof tokenResponse.access_token !== "string" || tokenResponse.access_token.length === 0) {
        throw new Error("The sign-in response does not contain an access token.");
      }

      setAccessToken(tokenResponse.access_token);
      setExpiresAt(tokenExpiresAt);
      const authenticatedUser = await authApi.me();
      if (sessionGenerationRef.current !== signInGeneration) {
        throw new Error("The sign-in attempt was superseded by another session.");
      }
      if (Date.now() >= tokenExpiresAt) {
        clearSession();
        throw new Error("The access token expired before authentication could be verified.");
      }
      setUser(authenticatedUser);
    } catch (error) {
      if (sessionGenerationRef.current === signInGeneration) {
        clearSession();
      }
      throw error;
    } finally {
      if (sessionGenerationRef.current === signInGeneration) {
        setIsLoading(false);
      }
    }
  }, [clearSession]);

  const signOut = clearSession;

  const value = useMemo(
    () => ({ user, isLoading, signIn, signOut }),
    [user, isLoading, signIn, signOut],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used within AuthProvider.");
  }
  return context;
}