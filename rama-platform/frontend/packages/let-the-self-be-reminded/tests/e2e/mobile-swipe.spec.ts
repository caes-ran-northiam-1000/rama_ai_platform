import { expect, test } from '@playwright/test';

test.use({ viewport: { width: 390, height: 844 } });

test('phone layout shows a list switcher and a new-reminder button', async ({ page }) => {
  await page.goto('/');

  await page.getByRole('button', { name: 'Create your first list' }).click();
  const nameField = page.getByRole('textbox', { name: 'New list name' });
  await nameField.fill('Daily Orientation');
  await nameField.press('Enter');
  await nameField.fill('Evening reflection');
  await nameField.press('Enter');

  await page.getByRole('button', { name: 'Close sidebar' }).click();

  await expect(page.getByRole('button', { name: 'New reminder' })).toBeVisible();

  const switcher = page.getByRole('navigation', { name: 'Jump to list' });
  await switcher.getByRole('button', { name: /Evening reflection/ }).click();

  await expect(
    page.locator('[data-list-id]').filter({ hasText: 'Evening reflection' }),
  ).toBeInViewport();
});
