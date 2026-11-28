/**
 * RESII In-Page Animator & Mascot Engine
 *
 * Implements:
 * 1. Floating bottom-left status pill with progress bar, stop control, and completion counter.
 * 2. Animated green companion mascot that travels field-by-field and types into inputs.
 * 3. Green (#22c55e) verified borders and Purple (#a855f7) AI-inferred borders.
 * 4. "Answered for you" attached badges on AI-generated fields.
 * 5. Realistic typing cadence with full React/Vue/Angular synthetic event dispatch.
 */

export interface MascotPosition {
  top: number;
  left: number;
}

export class InPageAnimator {
  private overlayContainer: HTMLDivElement | null = null;
  private pillElement: HTMLDivElement | null = null;
  private mascotElement: HTMLDivElement | null = null;
  private badgeElements: HTMLElement[] = [];
  private isStopped: boolean = false;
  private startTime: number = 0;

  constructor() {
    this.injectStyles();
  }

  private injectStyles() {
    if (document.getElementById('resii-animator-styles')) return;

    const style = document.createElement('style');
    style.id = 'resii-animator-styles';
    style.textContent = `
      @keyframes resiiPillSlideIn {
        from { transform: translateY(120%) scale(0.9); opacity: 0; }
        to { transform: translateY(0) scale(1); opacity: 1; }
      }
      @keyframes resiiMascotBounce {
        0%, 100% { transform: translateY(0) scale(1); }
        50% { transform: translateY(-8px) scale(1.05); }
      }
      @keyframes resiiMascotType {
        0%, 100% { transform: translateY(0) rotate(0deg); }
        25% { transform: translateY(-3px) rotate(-4deg); }
        75% { transform: translateY(-2px) rotate(4deg); }
      }
      @keyframes resiiCelebrate {
        0% { transform: scale(1) rotate(0deg); }
        25% { transform: scale(1.25) rotate(-10deg); }
        50% { transform: scale(1.3) rotate(10deg); }
        75% { transform: scale(1.2) rotate(-5deg); }
        100% { transform: scale(1) rotate(0deg); }
      }
      @keyframes resiiPulseGlow {
        0%, 100% { box-shadow: 0 0 0 2px rgba(34, 197, 94, 0.4), 0 0 16px rgba(34, 197, 94, 0.2); }
        50% { box-shadow: 0 0 0 4px rgba(34, 197, 94, 0.6), 0 0 24px rgba(34, 197, 94, 0.4); }
      }
      @keyframes resiiPulsePurple {
        0%, 100% { box-shadow: 0 0 0 2px rgba(168, 85, 247, 0.4), 0 0 16px rgba(168, 85, 247, 0.2); }
        50% { box-shadow: 0 0 0 4px rgba(168, 85, 247, 0.6), 0 0 24px rgba(168, 85, 247, 0.4); }
      }

      .resii-field-verified {
        border: 2px solid #22c55e !important;
        background-color: rgba(34, 197, 94, 0.04) !important;
        box-shadow: 0 0 0 3px rgba(34, 197, 94, 0.25) !important;
        transition: border-color 0.3s ease, box-shadow 0.3s ease !important;
      }

      .resii-field-ai-answered {
        border: 2px solid #a855f7 !important;
        background-color: rgba(168, 85, 247, 0.05) !important;
        box-shadow: 0 0 0 3px rgba(168, 85, 247, 0.25) !important;
        transition: border-color 0.3s ease, box-shadow 0.3s ease !important;
      }

      .resii-badge-pill {
        position: absolute;
        z-index: 2147483640;
        display: inline-flex;
        align-items: center;
        gap: 5px;
        background: #2e1065;
        color: #e9d5ff;
        border: 1px solid #7e22ce;
        border-radius: 9999px;
        padding: 2px 9px 2px 7px;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
        font-size: 11px;
        font-weight: 600;
        line-height: 16px;
        box-shadow: 0 4px 12px rgba(0, 0, 0, 0.35);
        pointer-events: none;
        user-select: none;
        animation: resiiPillSlideIn 0.25s cubic-bezier(0.16, 1, 0.3, 1);
      }
    `;
    (document.head || document.documentElement).appendChild(style);
  }

  /**
   * Starts the autofill animation session. Creates pill and mascot elements.
   */
  startSession(totalFields: number, onStop?: () => void): void {
    this.isStopped = false;
    this.startTime = Date.now();
    this.removeSession();

    // 1. Create root overlay container for positioning
    this.overlayContainer = document.createElement('div');
    this.overlayContainer.id = 'resii-animation-root';
    this.overlayContainer.style.cssText = `
      position: absolute;
      top: 0;
      left: 0;
      width: 100%;
      height: 100%;
      pointer-events: none;
      z-index: 2147483642;
    `;

    // 2. Create Floating Bottom-Left Pill
    this.pillElement = document.createElement('div');
    this.pillElement.id = 'resii-floating-pill';
    this.pillElement.style.cssText = `
      position: fixed;
      bottom: 24px;
      left: 24px;
      z-index: 2147483645;
      display: flex;
      align-items: center;
      gap: 12px;
      padding: 8px 14px;
      background: #121214;
      border: 1px solid #27272a;
      border-radius: 9999px;
      color: #ffffff;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 13px;
      font-weight: 500;
      box-shadow: 0 16px 36px -4px rgba(0, 0, 0, 0.6), 0 0 0 1px rgba(255, 255, 255, 0.08);
      pointer-events: auto;
      animation: resiiPillSlideIn 0.3s cubic-bezier(0.16, 1, 0.3, 1);
      transition: all 0.3s ease;
    `;

    this.updatePillProgress(0, totalFields);

    // 3. Create Cute Mascot
    this.mascotElement = document.createElement('div');
    this.mascotElement.id = 'resii-mascot';
    this.mascotElement.style.cssText = `
      position: absolute;
      width: 48px;
      height: 48px;
      z-index: 2147483644;
      pointer-events: none;
      transition: top 0.45s cubic-bezier(0.34, 1.56, 0.64, 1),
                  left 0.45s cubic-bezier(0.34, 1.56, 0.64, 1),
                  opacity 0.2s ease,
                  transform 0.3s ease;
      display: none;
      filter: drop-shadow(0 8px 16px rgba(22, 163, 74, 0.35));
    `;

    this.mascotElement.innerHTML = `
      <svg viewBox="0 0 100 100" width="48" height="48" fill="none" xmlns="http://www.w3.org/2000/svg">
        <!-- Mascot Body -->
        <path d="M50 8C26.8 8 10 24.8 10 50C10 75.2 26.8 92 50 92C73.2 92 90 75.2 90 50C90 24.8 73.2 8 50 8Z" fill="url(#resii_mascot_grad)"/>
        <!-- Soft highlight -->
        <ellipse cx="44" cy="24" rx="26" ry="12" fill="white" fill-opacity="0.22"/>
        <!-- Left Eye (Big cartoon) -->
        <circle cx="34" cy="46" r="13" fill="white"/>
        <circle class="resii-pupil-left" cx="37" cy="47" r="7" fill="#18181b"/>
        <circle cx="40" cy="44" r="2.5" fill="white"/>
        <!-- Right Eye -->
        <circle cx="66" cy="46" r="13" fill="white"/>
        <circle class="resii-pupil-right" cx="69" cy="47" r="7" fill="#18181b"/>
        <circle cx="72" cy="44" r="2.5" fill="white"/>
        <!-- Cute Smile -->
        <path d="M43 66C47 70 53 70 57 66" stroke="#064e3b" stroke-width="3.5" stroke-linecap="round"/>
        <!-- Rosy Cheeks -->
        <ellipse cx="23" cy="58" rx="6" ry="4" fill="#f43f5e" fill-opacity="0.35"/>
        <ellipse cx="77" cy="58" rx="6" ry="4" fill="#f43f5e" fill-opacity="0.35"/>
        <!-- Tiny hands holding pen/tablet -->
        <path d="M22 68C18 72 16 80 22 84" stroke="#16a34a" stroke-width="4" stroke-linecap="round"/>
        <path d="M78 68C82 72 84 80 78 84" stroke="#16a34a" stroke-width="4" stroke-linecap="round"/>
        <defs>
          <linearGradient id="resii_mascot_grad" x1="10" y1="8" x2="90" y2="92" gradientUnits="userSpaceOnUse">
            <stop stop-color="#4ade80"/>
            <stop offset="0.65" stop-color="#22c55e"/>
            <stop offset="1" stop-color="#15803d"/>
          </linearGradient>
        </defs>
      </svg>
    `;

    document.body.appendChild(this.overlayContainer);
    document.body.appendChild(this.pillElement);
    this.overlayContainer.appendChild(this.mascotElement);

    // Stop button click handler
    const stopBtn = this.pillElement.querySelector('#resii-pill-stop');
    if (stopBtn) {
      stopBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        this.isStopped = true;
        if (onStop) onStop();
        this.finishSession(0, 0, true);
      });
    }
  }

  /**
   * Updates progress inside the floating pill.
   */
  updatePillProgress(current: number, total: number): void {
    if (!this.pillElement || this.isStopped) return;

    const percent = total > 0 ? Math.round((current / total) * 100) : 0;

    this.pillElement.innerHTML = `
      <div style="display: flex; align-items: center; justify-content: center; width: 22px; height: 22px; color: #a1a1aa;">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round">
          <line x1="3" y1="6" x2="21" y2="6"/>
          <line x1="3" y1="12" x2="21" y2="12"/>
          <line x1="3" y1="18" x2="21" y2="18"/>
        </svg>
      </div>
      <span style="font-weight: 600; color: #f4f4f5; font-size: 13px; white-space: nowrap;">
        Filling ${current} of ${total}
      </span>
      <div style="width: 70px; height: 6px; background: #27272a; border-radius: 9999px; overflow: hidden; margin: 0 4px;">
        <div style="width: ${percent}%; height: 100%; background: #22c55e; border-radius: 9999px; transition: width 0.3s ease;"></div>
      </div>
      <button id="resii-pill-stop" style="
        display: flex;
        align-items: center;
        gap: 5px;
        background: #27272a;
        color: #ef4444;
        border: none;
        border-radius: 9999px;
        padding: 4px 10px;
        font-size: 12px;
        font-weight: 600;
        cursor: pointer;
        transition: all 0.2s ease;
      ">
        <span style="width: 7px; height: 7px; background: #ef4444; border-radius: 1px;"></span>
        Stop
      </button>
    `;
  }

  /**
   * Moves the cute mascot next to the target element and applies typing effect.
   */
  async travelToField(el: HTMLElement, isAiAnswered: boolean = false): Promise<void> {
    if (!this.mascotElement || this.isStopped) return;

    const rect = el.getBoundingClientRect();
    const scrollX = window.pageXOffset || document.documentElement.scrollLeft;
    const scrollY = window.pageYOffset || document.documentElement.scrollTop;

    // Position mascot slightly to the right or left of the input
    let targetLeft = rect.right + scrollX + 12;
    let targetTop = rect.top + scrollY - 6;

    // If close to right viewport edge, position to the left of the input
    if (rect.right + 70 > window.innerWidth) {
      targetLeft = Math.max(12, rect.left + scrollX - 56);
    }

    this.mascotElement.style.display = 'block';
    this.mascotElement.style.left = `${targetLeft}px`;
    this.mascotElement.style.top = `${targetTop}px`;
    this.mascotElement.style.opacity = '1';

    // Start mascot typing/bobbing motion
    this.mascotElement.style.animation = 'resiiMascotType 0.25s infinite ease-in-out';

    // Scroll into view gently if element is offscreen
    if (rect.top < 60 || rect.bottom > window.innerHeight - 80) {
      el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
  }

  /**
   * Types text into input or textarea with realistic cadence and native event triggers.
   */
  async typeValueIntoElement(
    el: HTMLInputElement | HTMLTextAreaElement | HTMLElement,
    text: string,
    isAiAnswered: boolean = false
  ): Promise<void> {
    if (this.isStopped) return;

    // Highlight border while typing
    el.classList.add(isAiAnswered ? 'resii-field-ai-answered' : 'resii-field-verified');

    if ('value' in el) {
      const inputEl = el as HTMLInputElement | HTMLTextAreaElement;
      inputEl.focus();

      // Native React 16+ value setter bypass
      const prototype = Object.getPrototypeOf(inputEl);
      const descriptor = Object.getOwnPropertyDescriptor(prototype, 'value');
      const nativeSetter = descriptor?.set || ((val: string) => { inputEl.value = val; });

      // Fast typing simulation: 3-5 chars per tick for smooth yet swift experience
      const chars = Array.from(text);
      let currentVal = '';
      const chunkSize = Math.max(1, Math.ceil(chars.length / 10));

      for (let i = 0; i < chars.length; i += chunkSize) {
        if (this.isStopped) break;
        currentVal += chars.slice(i, i + chunkSize).join('');
        nativeSetter.call(inputEl, currentVal);

        // Native input event
        inputEl.dispatchEvent(new Event('input', { bubbles: true, cancelable: true }));
        await this.sleep(18);
      }

      // Final complete set & change + blur events
      nativeSetter.call(inputEl, text);
      inputEl.dispatchEvent(new Event('input', { bubbles: true, cancelable: true }));
      inputEl.dispatchEvent(new Event('change', { bubbles: true, cancelable: true }));
      inputEl.dispatchEvent(new Event('blur', { bubbles: true, cancelable: true }));
    } else {
      // ContentEditable or custom element
      el.textContent = text;
      el.dispatchEvent(new Event('input', { bubbles: true, cancelable: true }));
      el.dispatchEvent(new Event('change', { bubbles: true, cancelable: true }));
    }

    // Stop typing animation on mascot
    if (this.mascotElement) {
      this.mascotElement.style.animation = 'resiiMascotBounce 1.5s infinite ease-in-out';
    }

    // Attach AI badge if applicable
    if (isAiAnswered) {
      this.attachAiBadge(el, 'Answered for you');
    }
  }

  /**
   * Attaches a floating purple badge `[ ≡ ] Answered for you` to an AI-inferred input.
   */
  attachAiBadge(el: HTMLElement, label: string = 'Answered for you'): void {
    if (!this.overlayContainer) return;

    const rect = el.getBoundingClientRect();
    const scrollX = window.pageXOffset || document.documentElement.scrollLeft;
    const scrollY = window.pageYOffset || document.documentElement.scrollTop;

    const badge = document.createElement('div');
    badge.className = 'resii-badge-pill';
    badge.style.left = `${rect.right + scrollX - 128}px`;
    badge.style.top = `${rect.top + scrollY - 11}px`;

    badge.innerHTML = `
      <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round">
        <line x1="3" y1="6" x2="21" y2="6"/>
        <line x1="3" y1="12" x2="21" y2="12"/>
        <line x1="3" y1="18" x2="21" y2="18"/>
      </svg>
      <span>${label}</span>
    `;

    this.overlayContainer.appendChild(badge);
    this.badgeElements.push(badge);
  }

  /**
   * Finishes session: displays celebratory completion state in pill, hides mascot after cheerful celebration.
   */
  finishSession(filledCount: number, totalCount: number, wasCancelled: boolean = false): void {
    if (this.mascotElement) {
      if (!wasCancelled) {
        this.mascotElement.style.animation = 'resiiCelebrate 0.6s ease-in-out';
        setTimeout(() => {
          if (this.mascotElement) this.mascotElement.style.opacity = '0';
        }, 1200);
      } else {
        this.mascotElement.style.opacity = '0';
      }
    }

    if (!this.pillElement) return;

    const elapsedSeconds = ((Date.now() - this.startTime) / 1000).toFixed(1);

    if (wasCancelled) {
      this.pillElement.innerHTML = `
        <span style="color: #ef4444; font-weight: 600; font-size: 13px;">Autofill stopped</span>
        <button id="resii-pill-close" style="
          background: #27272a;
          color: #a1a1aa;
          border: none;
          border-radius: 9999px;
          padding: 3px 8px;
          font-size: 11px;
          cursor: pointer;
        ">Close</button>
      `;
    } else {
      this.pillElement.innerHTML = `
        <div style="display: flex; align-items: center; justify-content: center; width: 20px; height: 20px; background: #22c55e; border-radius: 9999px; color: #ffffff;">
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">
            <polyline points="20 6 9 17 4 12"/>
          </svg>
        </div>
        <span style="font-weight: 600; color: #f4f4f5; font-size: 13px;">
          ${filledCount} filled • ${elapsedSeconds}s
        </span>
        <button id="resii-pill-close" style="
          background: #27272a;
          color: #d4d4d8;
          border: none;
          border-radius: 9999px;
          padding: 3px 9px;
          font-size: 11px;
          font-weight: 500;
          cursor: pointer;
          margin-left: 4px;
        ">Done</button>
      `;
    }

    const closeBtn = this.pillElement.querySelector('#resii-pill-close');
    if (closeBtn) {
      closeBtn.addEventListener('click', () => {
        this.removeSession();
      });
    }

    // Auto-remove pill after 7 seconds
    setTimeout(() => {
      this.removePill();
    }, 7000);
  }

  removePill(): void {
    if (this.pillElement) {
      this.pillElement.style.opacity = '0';
      this.pillElement.style.transform = 'translateY(120%) scale(0.9)';
      setTimeout(() => {
        this.pillElement?.remove();
        this.pillElement = null;
      }, 300);
    }
  }

  removeSession(): void {
    this.removePill();
    if (this.overlayContainer) {
      this.overlayContainer.remove();
      this.overlayContainer = null;
      this.mascotElement = null;
      this.badgeElements = [];
    }
  }

  getIsStopped(): boolean {
    return this.isStopped;
  }

  private sleep(ms: number): Promise<void> {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }
}

export const inPageAnimator = new InPageAnimator();
