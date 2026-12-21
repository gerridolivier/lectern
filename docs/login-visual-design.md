# Bloom: floral sign-in

The original visual design from 10 November 2026 now serves as the local
dashboard’s sign-in page. Start `lectern-web` and open
`http://127.0.0.1:8812/setup`. The source is
`src/lectern/web/static/login.html` with `login.css`, `login.js`, and the
original floral illustrations.

## Design decisions

- **Soft decoration, clear task.** Cream paper and pastel flowers establish the
  mood. The white connection card, dark text, and sage action button establish
  the task. Flowers sit outside the controls so they do not compete with labels.
- **Original cartoon botanicals.** White daisies with golden centers echo the
  user's first reference. A pink branching blossom echoes the second. Pale
  blue and lavender flowers complete the requested palette. The SVGs were drawn
  for this project; the watermarked references were not copied into its assets.
- **Friendly without visual clutter.** A restrained serif headline adds warmth;
  the system sans-serif keeps labels and instructions familiar. The primary
  action is visually consistent across all three connection methods.
- **A smaller introduction on phones.** The bouquet becomes a small corner
  illustration and the introduction shortens, giving the form more room.
- **Reusable foundations.** All colors use isolated `--bloom-*` tokens. SVGs and
  tokens can be reused if the user later approves a dashboard direction. No
  dashboard colors or global styles were changed.

## Palette

| Token | Color | Role |
| --- | --- | --- |
| `--bloom-paper` | `#fcfaf7` | Warm page background |
| `--bloom-surface` | `#ffffff` | Focused connection card |
| `--bloom-ink` | `#333930` | Main text |
| `--bloom-muted` | `#62675e` | Secondary text |
| `--bloom-sage` | `#536648` | Main action |
| `--bloom-blush` | `#f7e2e1` | Light red/pink accents |
| `--bloom-blue` | `#e4edf8` | Light blue accents |
| `--bloom-lavender` | `#ece7f5` | Light purple accents |

## Accessibility and interaction

The page uses a labelled native select and radio group, a skip link, visible
keyboard focus, and native modal dialogs. Decorative artwork is excluded from
the accessibility tree. Reduced motion and forced colors have dedicated CSS
rules. Automatic connection and QR import are disabled and labelled “Coming soon.”

Measured contrast: main text on the page background **11.4:1**, secondary text
on white **5.8:1**, primary button text **6.25:1**. The large lavender display
text measures **4.07:1**. These checks cover the measured pairs, not a complete
accessibility certification.

Setup starts with a blank Moodle site address. The dashboard detects the
site's mobile sign-in method and opens a dialog for either a username and
password or a pasted app launch link. It verifies the resulting Moodle token
before saving and opening Today. Site settings and the token warning link back
to setup.

Browser tests used simulated Moodle responses to exercise both login methods
and verify that both connections appeared in Site settings.
