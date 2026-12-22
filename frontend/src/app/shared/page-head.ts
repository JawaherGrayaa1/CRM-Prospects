import { Component, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Icon } from './icon';

export interface Crumb { label: string; link?: string | string[]; }

/** Module title and breadcrumb, laid out like every Wind ERP page. */
@Component({
  selector: 'app-page-head',
  imports: [RouterLink, Icon],
  template: `
    <h1>Prospection</h1>
    <nav class="crumbs" aria-label="Fil d'Ariane">
      <a routerLink="/">Prospection</a>
      @for (c of trail(); track $index; let last = $last) {
        <app-icon name="right" [class.current]="last" />
        @if (c.link && !last) { <a [routerLink]="c.link">{{ c.label }}</a> }
        @else { <span [class.current]="last" [attr.aria-current]="last ? 'page' : null" dir="auto">{{ c.label }}</span> }
      }
    </nav>
  `,
})
export class PageHead {
  trail = input.required<Crumb[]>();
}
