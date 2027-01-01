// The login with a passkey: the browser prompt, which can also start on its own.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { api, unwrap } from "@/api/client";
import type { AuthenticationCredentialIn } from "@/api/types";
import { rememberDevicePasskey, setAutoPasskeyEnabled } from "@/lib/passkeyDevice";
import { PasskeyCancelledError, signInWithPasskey } from "@/lib/passkeys";
import { saveLogin } from "@/lib/session";

/** Logs in with a passkey. With `autoStart`, the prompt opens one time, when the page is visible. */
export function usePasskeyLogin(autoStart: boolean) {
  const queryClient = useQueryClient();
  const prompt = useRef<AbortController | null>(null);
  const autoStarted = useRef(false);
  const [manual, setManual] = useState(false);

  const { mutate, reset, error, isPending } = useMutation({
    mutationFn: async () => {
      prompt.current?.abort();
      const controller = new AbortController();
      prompt.current = controller;
      try {
        const options = unwrap(await api.POST("/api/auth/passkey/begin"));
        if (controller.signal.aborted) throw new PasskeyCancelledError();
        const finish = async (credential: AuthenticationCredentialIn) => {
          const result = unwrap(await api.POST("/api/auth/passkey/finish", { body: credential }));
          rememberDevicePasskey(credential);
          return result;
        };
        return await signInWithPasskey(options, finish, controller.signal);
      } finally {
        if (prompt.current === controller) prompt.current = null;
      }
    },
    onSuccess: (result) => {
      setAutoPasskeyEnabled(true);
      saveLogin(queryClient, result);
    },
    onSettled: () => {
      setManual(false);
    },
  });

  // Close an open prompt when the admin leaves the page.
  useEffect(() => {
    return () => {
      prompt.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (!autoStart || autoStarted.current) return;

    let startedHere = false;
    function startWhenVisible() {
      if (autoStarted.current || document.hidden) return;
      autoStarted.current = true;
      startedHere = true;
      mutate();
    }

    startWhenVisible();
    document.addEventListener("visibilitychange", startWhenVisible);
    return () => {
      document.removeEventListener("visibilitychange", startWhenVisible);
      // React StrictMode mounts two times: the second mount can start the prompt again.
      if (startedHere && prompt.current) {
        prompt.current.abort();
        autoStarted.current = false;
      }
    };
  }, [autoStart, mutate]);

  return {
    error,
    /** The admin started the prompt. A prompt that started on its own does not block the form. */
    busy: isPending && manual,
    start: () => {
      setManual(true);
      mutate();
    },
    /** Close an open prompt and forget its error. */
    cancel: () => {
      prompt.current?.abort();
      reset();
    },
  };
}
