import { Component, inject } from '@angular/core';
import { Toasts } from '../core/toasts';
import { Icon } from './icon';

/** Short messages in the corner of the screen; the page behind stays usable. */
@Component({
  selector: 'app-toaster',
  imports: [Icon],
  template: `
    <div class="toasts" role="alert" aria-atomic="false" (mouseenter)="toasts.pause()" (mouseleave)="toasts.resume()"
      (focusin)="toasts.pause()" (focusout)="toasts.resume()">
      @for (t of toasts.items(); track t.id) {
        <div class="toast"><app-icon name="info" /><p>{{ t.text }}</p>
          <button type="button" class="plain" aria-label="Fermer le message" title="Fermer" (click)="toasts.dismiss(t.id)"><app-icon name="close" /></button></div>
      }
    </div>
  `,
})
export class Toaster {
  toasts = inject(Toasts);
}
