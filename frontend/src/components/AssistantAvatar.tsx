import React from 'react';

export type AvatarExpression = 'neutral' | 'thinking' | 'concerned';

interface AssistantAvatarProps {
  expression?: AvatarExpression;
  size?: number;
  className?: string;
}

export const AssistantAvatar: React.FC<AssistantAvatarProps> = ({
  expression = 'neutral',
  size = 28,
  className = '',
}) => {
  const labelMap: Record<AvatarExpression, string> = {
    neutral: 'Assistant avatar: neutral',
    thinking: 'Assistant avatar: thinking',
    concerned: 'Assistant avatar: concerned',
  };

  return (
    <span
      className={`assistant-avatar${className ? ` ${className}` : ''}`}
      data-expression={expression}
      role="img"
      aria-label={labelMap[expression]}
    >
      <svg
        width={size}
        height={size}
        viewBox="0 0 28 28"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        aria-hidden="true"
      >
        <rect
          x="1.5"
          y="1.5"
          width="25"
          height="25"
          rx="7"
          fill="var(--surface)"
          stroke="var(--border-strong, var(--border))"
          strokeWidth="1.5"
        />
        {expression === 'thinking' ? (
          <>
            <line x1="8.5" y1="11.5" x2="11.5" y2="11.5" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
            <line x1="16.5" y1="11.5" x2="19.5" y2="11.5" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" />
            <circle cx="14" cy="17.5" r="1.4" fill="currentColor" />
          </>
        ) : expression === 'concerned' ? (
          <>
            <circle cx="10" cy="11.5" r="1.4" fill="currentColor" />
            <circle cx="18" cy="11.5" r="1.4" fill="currentColor" />
            <path
              d="M10 18.5C11.2 16.9 16.8 16.9 18 18.5"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
            />
          </>
        ) : (
          <>
            <circle cx="10" cy="11.5" r="1.4" fill="currentColor" />
            <circle cx="18" cy="11.5" r="1.4" fill="currentColor" />
            <path
              d="M10 16.8C11.4 18.6 16.6 18.6 18 16.8"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
            />
          </>
        )}
      </svg>
    </span>
  );
};
