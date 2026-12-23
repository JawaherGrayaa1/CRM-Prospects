import { Component, computed, inject, input } from '@angular/core';
import { DomSanitizer } from '@angular/platform-browser';

/** Shows email HTML as it will look, isolated from the app: the empty sandbox blocks
    scripts, forms and access to this page, and the server escapes all text it puts in. */
@Component({
  selector: 'app-email-frame',
  template: `<iframe sandbox="" [title]="title()" [srcdoc]="doc()" [style.height.px]="height()"></iframe>`,
  styles: `:host { display: block; } iframe { display: block; width: 100%; border: 1px solid var(--line-soft); border-radius: 4px; background: #fff; }`,
})
export class EmailFrame {
  private sanitizer = inject(DomSanitizer);
  html = input.required<string>();
  title = input.required<string>();
  height = input(420);
  doc = computed(() => this.sanitizer.bypassSecurityTrustHtml(this.html()));
}
