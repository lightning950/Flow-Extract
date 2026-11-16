import React from 'react';
import type { FilterChipData } from '../utils/filterEngine';

interface FilterChipProps {
  data: FilterChipData;
  onRemove: (fieldKey: string) => void;
  onClickField: (fieldKey: string) => void;
}

export const FilterChip: React.FC<FilterChipProps> = ({
  data,
  onRemove,
  onClickField,
}) => {
  const { fieldKey, fieldLabel, displayValue, fullTooltip } = data;

  return (
    <div className="filter-chip-wrapper">
      <div
        className="filter-chip"
        role="button"
        tabIndex={0}
        onClick={() => onClickField(fieldKey)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            onClickField(fieldKey);
          }
        }}
        aria-label={`${fieldLabel} filter: ${displayValue}. Click to edit.`}
      >
        <span className="chip-field">{fieldLabel}</span>
        <strong className="chip-val" title={fullTooltip}>
          {displayValue}
        </strong>
        <button
          type="button"
          className="chip-remove-btn"
          aria-label={`Remove ${fieldLabel} filter`}
          onClick={(e) => {
            e.stopPropagation();
            onRemove(fieldKey);
          }}
        >
          <svg
            width="10"
            height="10"
            viewBox="0 0 12 12"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
          >
            <line x1="2" y1="2" x2="10" y2="10" />
            <line x1="10" y1="2" x2="2" y2="10" />
          </svg>
        </button>
      </div>
      <div className="chip-tooltip" role="tooltip">
        {fullTooltip}
      </div>
    </div>
  );
};
