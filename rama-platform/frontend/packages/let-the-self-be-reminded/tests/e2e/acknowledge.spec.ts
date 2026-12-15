import { expect, test } from '@playwright/test';

test('acknowledging a reminder persists across reloads', async ({ page }) => {
  await page.goto('/');

  await page.getByRole('button', { name: 'Create your first list' }).click();
  await page.getByRole('textbox', { name: 'New list name' }).fill('Non-Duality');
  await page.keyboard.press('Enter');

  await page.getByRole('textbox', { name: 'Add a reminder' }).fill('Stillness behind thought');
  await page.keyboard.press('Enter');

  const checkbox = page.getByRole('checkbox', { name: 'Stillness behind thought' });
  await checkbox.check();
  await expect(checkbox).toBeChecked();

  // Allow the debounced save to finish before reloading.
  await expect
    .poll(async () =>
      page.evaluate(
        () =>
          new Promise<boolean>((resolve) => {
            const req = indexedDB.open('let-the-self-be-reminded');
            req.onsuccess = () => {
              const tx = req.result.transaction('kv', 'readonly').objectStore('kv').get('snapshot');
              tx.onsuccess = () => resolve(JSON.stringify(tx.result).includes('"acknowledgedOn":"'));
            };
            req.onerror = () => resolve(false);
          }),
      ),
    )
    .toBe(true);

  await page.reload();
  await expect(page.getByRole('checkbox', { name: 'Stillness behind thought' })).toBeChecked();
});
