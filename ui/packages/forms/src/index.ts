/**
 * The forms kit (blueprint 12 §4): React Hook Form with Zod schemas, and one mapping
 * from the API's field errors (the ApiResponse `errors[]`, HTTP 400) into form state.
 */
import { zodResolver } from "@hookform/resolvers/zod";
import {
  useForm,
  type FieldValues,
  type Path,
  type Resolver,
  type UseFormProps,
  type UseFormReturn,
} from "react-hook-form";
import type { z } from "zod";

export * from "./schemas";

/** `useForm` with a Zod schema as the resolver. Validates on submit, then on change. */
export function useZodForm<TSchema extends z.ZodType<FieldValues, FieldValues>>(
  schema: TSchema,
  options: Omit<UseFormProps<z.input<TSchema>, unknown, z.output<TSchema>>, "resolver"> = {},
): UseFormReturn<z.input<TSchema>, unknown, z.output<TSchema>> {
  return useForm<z.input<TSchema>, unknown, z.output<TSchema>>({
    mode: "onSubmit",
    reValidateMode: "onChange",
    shouldFocusError: true,
    ...options,
    resolver: zodResolver(schema) as unknown as Resolver<z.input<TSchema>, unknown, z.output<TSchema>>,
  });
}

interface FieldErrorLike {
  field: string;
  message: string;
}

/**
 * Puts the API's field errors on the matching form fields. Returns true when at least
 * one landed, so the caller knows whether to show a form-level message instead.
 */
export function applyFieldErrors<TValues extends FieldValues>(
  form: Pick<UseFormReturn<TValues, unknown, unknown>, "setError" | "getValues">,
  error: unknown,
): boolean {
  const list = (error as { fieldErrors?: FieldErrorLike[] } | null)?.fieldErrors;
  if (!Array.isArray(list) || list.length === 0) return false;
  const known = Object.keys(form.getValues());
  let applied = false;
  for (const item of list) {
    if (!known.includes(item.field)) continue;
    form.setError(item.field as Path<TValues>, { type: "server", message: item.message });
    applied = true;
  }
  return applied;
}
