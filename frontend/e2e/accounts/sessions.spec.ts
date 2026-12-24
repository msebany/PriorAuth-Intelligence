import { expect, test } from "@playwright/test"

import { apiAs, createAccount, SESSION_ENDED, signIn, takeNewAddress } from "./support"

/**
 * Guide ch. 10, ACC-19 (active sessions list): one person signs in on a laptop and a phone (two
 * browser contexts with their own user agents). On the laptop, My account lists both, marks
 * "This device", and signs the phone out; the phone's next click ends its session while the
 * laptop stays signed in.
 */

const LAPTOP_UA =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
const PHONE_UA =
  "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1"

test("signing out one device ends only that device", async ({ browser }) => {
  const laptopContext = await browser.newContext({ userAgent: LAPTOP_UA })
  const phoneContext = await browser.newContext({ userAgent: PHONE_UA })
  const laptop = await laptopContext.newPage()
  const phone = await phoneContext.newPage()

  const adminApi = await apiAs("admin")
  const me = await createAccount(adminApi, laptop, "reviewer", "sessions")
  await adminApi.dispose()

  await takeNewAddress(phone)
  await signIn(phone, me.username, me.password)
  await takeNewAddress(laptop)
  await signIn(laptop, me.username, me.password)

  await laptop.goto("/account")
  const list = laptop.getByRole("list", { name: "Your sessions" })
  await expect(list.getByRole("listitem")).toHaveCount(2)
  const thisDevice = list.getByRole("listitem").filter({ hasText: "This device" })
  await expect(thisDevice).toContainText("Chrome on Windows")
  await expect(list.getByRole("listitem").filter({ hasText: "Safari on iPhone" })).toContainText(
    "Active"
  )

  await laptop.getByRole("button", { name: /Sign out Safari on iPhone/ }).click()
  await laptop.getByRole("dialog").getByRole("button", { name: "Sign out device" }).click()
  await expect(list.getByRole("listitem").filter({ hasText: "Safari on iPhone" })).toContainText(
    "Signed out"
  )

  // The phone's next click reaches the API, which refuses the signed-out session.
  await phone.getByRole("link", { name: "Evaluation" }).click()
  await phone.waitForURL(/\/login\?.*reason=ended/)
  await expect(phone.getByText(SESSION_ENDED)).toBeVisible()

  // The laptop is still signed in.
  await laptop.getByRole("link", { name: "Evaluation" }).click()
  await expect(laptop.getByRole("heading", { name: "Evaluation", level: 1 })).toBeVisible()

  await laptopContext.close()
  await phoneContext.close()
})
