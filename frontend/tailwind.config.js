/** @type {import('tailwindcss').Config} */
export default {
  darkMode: 'class',
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        bg: {
          main: '#080D14',
          sidebar: '#0B111B',
          card: '#111923',
          elevated: '#16212D',
        },
        border: {
          subtle: '#202C39',
        },
        accent: {
          cyan: '#00C8F5',
          lime: '#C6F64E',
          blue: '#3975FF',
          violet: '#A78BFA',
        },
        status: {
          success: '#22C55E',
          warning: '#F59E0B',
          critical: '#EF4444',
        },
        text: {
          primary: '#F1F5F9',
          secondary: '#94A3B8',
          muted: '#64748B',
        },
      },
      fontFamily: {
        sans: ['Inter', 'system-ui', 'sans-serif'],
        display: ['Space Grotesk', 'Inter', 'system-ui', 'sans-serif'],
        mono: ['JetBrains Mono', 'ui-monospace', 'monospace'],
      },
      borderRadius: {
        card: '10px',
        control: '8px',
      },
    },
  },
  plugins: [],
};
