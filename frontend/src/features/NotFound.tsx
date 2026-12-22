import { Link } from "react-router";
import { EmptyState, PageHeader } from "@/components/app/primitives";
import { buttonVariants } from "@/components/ui/button";

export default function NotFound() {
  return (
    <>
      <PageHeader title="Page not found" />
      <EmptyState title="There is nothing at this address" action={<Link className={buttonVariants({ variant: "secondary" })} to="/">Back to Today</Link>} />
    </>
  );
}
