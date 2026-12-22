import { Component, computed, input, output } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Icon } from './icon';

@Component({
  selector: 'app-paginator',
  imports: [FormsModule, Icon],
  template: `
    <div class="paginator">
      <label>Éléments par page
        <select [ngModel]="limit()" (ngModelChange)="limitChange.emit(+$event)">
          @for (n of sizes; track n) { <option [ngValue]="n">{{ n }}</option> }
        </select></label>
      <span>{{ total() ? offset() + 1 : 0 }} – {{ end() }} sur {{ total() }}</span>
      <span class="pages">
        <button type="button" class="plain" aria-label="Première page" [disabled]="!offset()" (click)="offsetChange.emit(0)"><app-icon name="first" /></button>
        <button type="button" class="plain" aria-label="Page précédente" [disabled]="!offset()" (click)="offsetChange.emit(offset() - limit())"><app-icon name="left" /></button>
        <button type="button" class="plain" aria-label="Page suivante" [disabled]="end() >= total()" (click)="offsetChange.emit(offset() + limit())"><app-icon name="right" /></button>
        <button type="button" class="plain" aria-label="Dernière page" [disabled]="end() >= total()" (click)="offsetChange.emit(lastOffset())"><app-icon name="last" /></button>
      </span>
    </div>
  `,
})
export class Paginator {
  total = input.required<number>();
  limit = input.required<number>();
  offset = input.required<number>();
  limitChange = output<number>();
  offsetChange = output<number>();
  sizes = [10, 25, 50, 100];
  end = computed(() => Math.min(this.offset() + this.limit(), this.total()));
  lastOffset = computed(() => Math.max(0, Math.ceil(this.total() / this.limit()) - 1) * this.limit());
}
