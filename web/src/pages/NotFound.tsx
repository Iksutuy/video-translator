import { Link } from "react-router-dom";

import { EmptyState } from "../components/Feedback";
import { buttonClassName } from "../components/ui/Button";

/** Fallback page for unknown client routes. */
export function NotFound(): React.JSX.Element {
  return (
    <EmptyState
      title="页面不存在"
      description="你访问的地址不存在或已被移动。"
      action={
        <Link to="/" className={buttonClassName({ variant: "filled" })}>
          返回译制台
        </Link>
      }
    />
  );
}
