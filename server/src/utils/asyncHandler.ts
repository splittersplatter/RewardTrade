import { Request, Response, NextFunction, RequestHandler } from "express";

/**
 * Wraps an async Express handler so any thrown error is forwarded to the
 * global error handler automatically — no try/catch boilerplate needed.
 *
 * @example
 *   router.get("/me", asyncHandler(async (req, res) => {
 *     const user = await UserService.findById(req.user.id);
 *     res.json(user);
 *   }));
 */
export function asyncHandler(
  fn: (req: Request, res: Response, next: NextFunction) => Promise<unknown>
): RequestHandler {
  return (req, res, next) => {
    fn(req, res, next).catch(next);
  };
}
