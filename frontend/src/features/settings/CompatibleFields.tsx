import { Field, Input } from "@/components/ui/input";

export function compatibleBase(value: string): string {
  try {
    const url = new URL(value.trim());
    return `${url.origin}${url.pathname.replace(/\/+$/, "")}`;
  } catch {
    return "";
  }
}

export function CompatibleFields({ baseUrl, model, onBaseUrl, onModel }: {
  baseUrl: string;
  model: string;
  onBaseUrl: (value: string) => void;
  onModel: (value: string) => void;
}) {
  return (
    <>
      <Field id="compatible-base-url" label="API base URL">
        <Input id="compatible-base-url" type="url" autoComplete="off" maxLength={1024}
          placeholder="API prefix, including /v1" value={baseUrl} onChange={(e) => onBaseUrl(e.target.value)} />
      </Field>
      <Field id="compatible-model" label="Model name">
        <Input id="compatible-model" autoComplete="off" maxLength={200}
          placeholder="provider/model" value={model} onChange={(e) => onModel(e.target.value)} />
      </Field>
      <p className="text-text-secondary">
        Your CV and job postings go to the service at this URL. That service may route requests to other providers.
        API keys are tied to the host you enter. Local servers can run without a key.
      </p>
      <p className="text-text-secondary">Choose a model that returns JSON. Spend limits use estimated prices for unlisted models.</p>
    </>
  );
}
