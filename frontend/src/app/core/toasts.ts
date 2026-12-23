import { Injectable, signal } from '@angular/core';

export interface Toast { id: number; text: string; }

const DURATION = 8000;
const MAX = 4;

@Injectable({ providedIn: 'root' })
export class Toasts {
  readonly items = signal<Toast[]>([]);
  private nextId = 0;
  private timers = new Map<number, ReturnType<typeof setTimeout>>();

  /** `text` may hold several lines. It replaces a message on screen that it repeats. */
  error(text: string): void {
    const lines = text.split('\n');
    const kept = this.items().filter((t) => !t.text.split('\n').some((l) => lines.includes(l))).slice(1 - MAX);
    for (const t of this.items()) if (!kept.includes(t)) this.stop(t.id);
    const toast = { id: this.nextId++, text };
    this.items.set([...kept, toast]);
    this.start(toast.id);
  }

  dismiss(id: number): void {
    this.stop(id);
    this.items.update((all) => all.filter((t) => t.id !== id));
  }

  /** Someone reading or tabbing through the messages keeps them on screen. */
  pause(): void { for (const t of this.items()) this.stop(t.id); }
  resume(): void { for (const t of this.items()) this.start(t.id); }

  private start(id: number) {
    this.stop(id);
    this.timers.set(id, setTimeout(() => this.dismiss(id), DURATION));
  }
  private stop(id: number) { clearTimeout(this.timers.get(id)); this.timers.delete(id); }
}
