// Symbole aus static/icons.svg. Ohne label rein schmückend, mit label liest ein Screenreader es vor.
export const icon = (name, label = "") =>
  `<svg class="ico" ${label ? `role="img" aria-label="${label}"` : 'aria-hidden="true"'}><use href="/static/icons.svg#${name}"/></svg>`;
