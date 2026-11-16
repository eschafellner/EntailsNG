// Run with: node --test scripts/tests/dashboard-modals.test.cjs
// Regression: Vollbild-Fenster (Check-in-QR, Zahlungs-QR) müssen beim Öffnen direkt unter <body>
// hängen. Steckt ein Fenster in einem Vorfahren mit transform/filter (z. B. Ticket-Karte),
// begrenzt der Browser position: fixed auf diesen Vorfahren und schneidet das Fenster ab.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../../static/js/dashboard.js'), 'utf8');

function node(name) {
  return {
    name, parentElement: null, children: [], style: { display: 'none' },
    appendChild(child) {
      if (child.parentElement) {
        child.parentElement.children = child.parentElement.children.filter(c => c !== child);
      }
      child.parentElement = this;
      this.children.push(child);
      return child;
    },
    addEventListener() {},
  };
}

function setup() {
  const body = node('body');
  const ticketCard = body.appendChild(node('ticket-card'));
  const qrModal = ticketCard.appendChild(node('qr-modal'));
  const paymentModal = ticketCard.appendChild(node('payment-qr-modal'));
  const byId = { 'qr-modal': qrModal, 'payment-qr-modal': paymentModal };
  const context = vm.createContext({
    document: { body, getElementById: id => byId[id] || null, addEventListener() {}, querySelectorAll: () => [] },
    window: {}, console, setInterval() {}, setTimeout() {}, fetch: () => new Promise(() => {}),
  });
  vm.runInContext(source, context);
  return { context, body, ticketCard, qrModal, paymentModal };
}

for (const [opener, closer, key] of [
  ['openQrModal', 'closeQrModal', 'qrModal'],
  ['openPaymentQrModal', 'closePaymentQrModal', 'paymentModal'],
]) {
  test(`${opener} hängt das Fenster an <body> statt in der Ticket-Karte zu bleiben`, () => {
    const env = setup();
    const modal = env[key];
    vm.runInContext(`${opener}()`, env.context);
    assert.equal(modal.parentElement, env.body);
    assert.ok(!env.ticketCard.children.includes(modal));
    assert.equal(modal.style.display, 'flex');

    vm.runInContext(`${closer}()`, env.context);
    assert.equal(modal.style.display, 'none');

    vm.runInContext(`${opener}()`, env.context);
    assert.equal(env.body.children.filter(c => c === modal).length, 1);
  });
}
