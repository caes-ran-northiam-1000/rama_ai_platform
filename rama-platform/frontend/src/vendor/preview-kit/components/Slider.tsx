import { useId, type InputHTMLAttributes } from "react";

export interface SliderProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "type"> {
  label: string;
  valueText?: string;
}

/** A labelled native range input; all native keyboard behavior is preserved. */
export function Slider({ label, valueText, id, ...props }: SliderProps) {
  const generatedId = useId();
  const inputId = id ?? generatedId;
  return (
    <label htmlFor={inputId}>
      <span>{label}</span>
      <input
        {...props}
        id={inputId}
        type="range"
        aria-label={label}
        aria-valuetext={valueText}
      />
    </label>
  );
}
