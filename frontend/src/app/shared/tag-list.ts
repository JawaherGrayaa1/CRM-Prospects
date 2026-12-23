import { Component, computed, input, signal } from '@angular/core';

/** The first few tags on show, the rest behind a "+N" button. */
@Component({
  selector: 'app-tag-list',
  template: `
    @for (t of shown(); track $index) { <span class="tag" dir="auto">{{ t }}</span> }
    @if (hidden().length) {
      <button type="button" class="tag more" [attr.aria-expanded]="open()" [title]="open() ? '' : hidden().join(', ')"
        [attr.aria-label]="open() ? 'Réduire : ' + label() : 'Afficher ' + hidden().length + ' de plus : ' + label()"
        (click)="open.set(!open())">{{ open() ? 'Réduire' : '+' + hidden().length }}</button>
    }
  `,
})
export class TagList {
  items = input.required<string[]>();
  label = input.required<string>();
  max = input(3);
  open = signal(false);
  // A "+1" takes as much room as the tag it hides, so one extra tag is simply shown.
  private cut = computed(() => (this.items().length > this.max() + 1 ? this.max() : this.items().length));
  hidden = computed(() => this.items().slice(this.cut()));
  shown = computed(() => (this.open() ? this.items() : this.items().slice(0, this.cut())));
}
