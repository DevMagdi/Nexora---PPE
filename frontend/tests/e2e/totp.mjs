/**
 * The six-digit code for a TOTP seed, computed the way an authenticator app does.
 *
 * The real-API specs sign in as accounts that must present a second factor. The serving seed
 * gives those accounts a known seed (tests/serving/seed.py: SERVING_TOTP_SECRET), so a spec
 * can compute the code instead of a person reading a phone.
 */
import { createHmac } from "node:crypto"

export const SERVING_TOTP_SECRET =
  process.env.SERVING_TOTP_SECRET ?? "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"

const STEP_SECONDS = 30
const DIGITS = 6

/** RFC 4648 base32, which is what authenticator seeds are written in. */
/** @param {string} secret @returns {Buffer} */
function base32Decode(secret) {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
  const cleaned = secret.replace(/=+$/, "").toUpperCase()
  let bits = 0
  let value = 0
  /** @type {number[]} */
  const out = []
  for (const char of cleaned) {
    const index = alphabet.indexOf(char)
    if (index < 0) throw new Error(`not a base32 secret: ${char}`)
    value = (value << 5) | index
    bits += 5
    if (bits >= 8) {
      out.push((value >>> (bits - 8)) & 0xff)
      bits -= 8
    }
  }
  return Buffer.from(out)
}

/** @param {Date} at @returns {number} */
function counter(at) {
  return Math.floor(at.getTime() / 1000 / STEP_SECONDS)
}

/**
 * @param {string} [secret]
 * @param {Date} [at]
 * @returns {string}
 */
export function totpCode(secret = SERVING_TOTP_SECRET, at = new Date()) {
  const key = base32Decode(secret)
  const message = Buffer.alloc(8)
  message.writeBigUInt64BE(BigInt(counter(at)))
  const digest = createHmac("sha1", key).update(message).digest()
  const offset = digest[digest.length - 1] & 0x0f
  const value =
    ((digest[offset] & 0x7f) << 24) |
    (digest[offset + 1] << 16) |
    (digest[offset + 2] << 8) |
    digest[offset + 3]
  return String(value % 10 ** DIGITS).padStart(DIGITS, "0")
}
