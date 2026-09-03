/**
 * A typed HTTP error that the global error handler recognises.
 * Throw this anywhere in a controller or service instead of res.status(...).
 *
 * @example
 *   throw new HttpError(404, "User not found");
 *   throw new HttpError(400, "Invalid currency code");
 */
export class HttpError extends Error {
  constructor(
    public readonly statusCode: number,
    message: string
  ) {
    super(message);
    this.name = "HttpError";
    // Maintains proper prototype chain in transpiled JS
    Object.setPrototypeOf(this, HttpError.prototype);
  }
}
