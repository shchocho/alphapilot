import { QueryObserver } from "@tanstack/react-query";
import { expect, test } from "vitest";
import { queryClient, showsOldData } from "./queries";

test("새로 받지 못해 옛 값을 보여 주는 조회만 다시 묻는다", async () => {
  let fail = false;
  const observer = new QueryObserver(queryClient, { queryKey: ["t"], queryFn: () => (fail ? Promise.reject(new Error("500")) : Promise.resolve("옛 값")), retry: false });
  const stop = observer.subscribe(() => undefined);
  await queryClient.refetchQueries({ queryKey: ["t"] });
  const query = queryClient.getQueryCache().find({ queryKey: ["t"] })!;
  const interval = queryClient.getDefaultOptions().queries!.refetchInterval as (q: typeof query) => number | false;
  expect([showsOldData(query), interval(query)]).toEqual([false, false]);

  fail = true;
  await queryClient.refetchQueries({ queryKey: ["t"] });
  expect(query.state.data).toBe("옛 값");
  expect([showsOldData(query), interval(query)]).toEqual([true, 20_000]);
  stop();
  queryClient.clear();
});
