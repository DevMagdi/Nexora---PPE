import { num } from "@/lib/formatters"
import type { HeadStates } from "@/types"

/**
 * What the checkpoint could actually say about the heads it saw.
 *
 * Three numbers, not one: a helmet, a worker with explicit negative evidence, and a head nobody
 * could read. The third is the reason this block exists. A head covered by a cap, a cloth cap or
 * a hijab often draws a hardhat box, so the helmet count is not a count of box detections and
 * the rate is not allowed to include the heads the system could not judge - a screen that folded
 * them in would say safe when it is not.
 */
export default function HeadStatePanel({ heads }: { heads: HeadStates }) {
  return (
    <section className="panel p-6" aria-label="حالة الخوذة على الرؤوس المرصودة">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="max-w-lg">
          <h2 className="text-sm font-medium">حالة الخوذة على الرؤوس</h2>
          <p className="mt-1 text-[10px] leading-relaxed text-muted-foreground">
            ما استطاع النظام الحكم عليه فعلًا، لا عدد صناديق الخوذة. رأس مغطّى بطاقية أو قبعة قماش
            أو حجاب قد يراه الوزن خوذة، فيظهر هنا «غير محسوم» ولا يُحسب ضمن النسبة.
          </p>
        </div>
        <div className="text-end">
          <div className="latin text-2xl">
            {heads.rate === null ? "—" : `${Math.round(heads.rate * 100)}%`}
          </div>
          <p className="mt-1 text-[10px] text-muted-foreground">
            {heads.rate === null
              ? "لا تُحسب: لم يمكن الحكم على أي رأس"
              : `من ${num(heads.counted)} رأسًا أمكن الحكم عليها`}
          </p>
        </div>
      </div>
      <div className="mt-5 grid grid-cols-3 gap-4 text-center">
        <div>
          <div className="latin text-lg">{num(heads.helmet)}</div>
          <p className="mt-1 text-[10px] text-muted-foreground">خوذة مؤكدة</p>
        </div>
        <div>
          <div className="latin text-lg text-destructive">{num(heads.no_helmet)}</div>
          <p className="mt-1 text-[10px] text-muted-foreground">بدون خوذة</p>
        </div>
        <div>
          <div className="latin text-lg">{num(heads.uncertain)}</div>
          <p className="mt-1 text-[10px] text-muted-foreground">غير محسوم — يحتاج مراجعة</p>
        </div>
      </div>
      {heads.uncertain > 0 && (
        <p className="notice mt-4" role="status">
          {num(heads.uncertain)} رأسًا لم يمكن الحكم على خوذته: ليست مخالفة، وليست التزامًا، وتحتاج
          نظرة بشرية على الكاميرا. النسبة أعلاه لا تحتسبها.
        </p>
      )}
    </section>
  )
}
