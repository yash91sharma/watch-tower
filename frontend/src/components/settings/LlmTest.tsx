// The "Test connection" button of the LLM fields, and its result.
import { useMutation } from "@tanstack/react-query";

import { api, unwrap } from "@/api/client";
import { LABELS } from "@/components/settings/fields";
import { Button } from "@/components/ui/button";
import { FormError } from "@/components/ui/FormError";
import { MutedText } from "@/components/ui/MutedText";

/** Tests the values of the form, also when they are not saved. */
export function useLlmTest(url: string, model: string) {
  const { mutate, reset, data, error, isPending } = useMutation({
    mutationFn: async () =>
      unwrap(await api.POST("/api/settings/llm/test", { body: { llm_url: url, llm_model: model } })),
  });
  return {
    start: () => {
      mutate();
    },
    reset,
    data,
    error,
    disabled: isPending || !url.trim() || !model.trim(),
  };
}

export function LlmTest({ test }: { test: ReturnType<typeof useLlmTest> }) {
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-3">
        <Button type="button" variant="outline" size="sm" disabled={test.disabled} onClick={test.start}>
          Test connection
        </Button>
        {test.data && <MutedText role="status">LLM connection works ({test.data.latency_ms} ms).</MutedText>}
      </div>
      <FormError error={test.error} labels={LABELS} />
    </div>
  );
}
