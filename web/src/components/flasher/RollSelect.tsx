import { useMemo } from "react";
import { rollChoices, rollChoiceText, type PpdRoll } from "../../flasher/label";

/** The label roll picker the bench and the step editor share: one row per
 *  label SIZE, the sizes a 12-character serial fits first, the rest below and
 *  disabled with the reason. The PPD key stays the stored value, so a step
 *  or a bench override saved before this list reads the same. */
export default function RollSelect({
  rolls, value, onChange, empty, procedure, dots, className, disabled, title,
}: {
  rolls: PpdRoll[];
  value: string;
  onChange: (size: string) => void;
  /** the first row, which stores "" */
  empty: string;
  /** the procedure's own roll, marked in the list */
  procedure?: string;
  dots?: number;
  className?: string;
  disabled?: boolean;
  title?: string;
}) {
  const choices = useMemo(
    () => rollChoices(rolls, dots ?? 3, [value, procedure ?? ""].filter(Boolean)),
    [rolls, dots, value, procedure],
  );
  const current = choices.find((c) => c.sizes.includes(value));
  const text = (c: (typeof choices)[number]) =>
    rollChoiceText(c) + (procedure && c.sizes.includes(procedure) ? " · the procedure's" : "");
  const fit = choices.filter((c) => c.fits);
  const small = choices.filter((c) => !c.fits);
  return (
    <select
      className={className}
      value={current ? current.size : value}
      onChange={(e) => onChange(e.target.value)}
      disabled={disabled}
      title={title}
    >
      <option value="">{empty}</option>
      {value && !current ? <option value={value}>{value} (not on this printer)</option> : null}
      <optgroup label="Fits a 12-character serial">
        {fit.map((c) => (
          <option key={c.size} value={c.size}>
            {text(c)}{c.turned ? " · turned" : ""}
          </option>
        ))}
      </optgroup>
      {small.length ? (
        <optgroup label="Too small for a 12-character serial">
          {small.map((c) => (
            <option key={c.size} value={c.size} disabled={c !== current} title={c.problem ?? undefined}>
              {text(c)}
            </option>
          ))}
        </optgroup>
      ) : null}
    </select>
  );
}
