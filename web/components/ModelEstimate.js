"use client";

/**
 * The final sale-price model's estimate for a past lot, made before the sale by a model trained
 * only on earlier sale years (crossr_core/price_predictions.py), next to what the horse brought.
 */

function dollars(n) {
  const v = Number(n);
  if (!Number.isFinite(v) || v <= 0) return "—";
  if (v >= 1e6) return `$${(v / 1e6).toFixed(v >= 1e7 ? 0 : 1)}M`;
  if (v >= 1e3) return `$${Math.round(v / 1e3).toLocaleString()}k`;
  return `$${Math.round(v).toLocaleString()}`;
}

function verdict(mp) {
  if (!mp.sold || !mp.actual_price) {
    return "Unsold (RNA): the final bid was below the reserve, so there's no price to compare.";
  }
  const ratio = mp.actual_price / mp.price;
  const pct = Math.round(Math.abs(ratio - 1) * 100);
  const side = pct < 5 ? "Sold right at the estimate" : `Sold ${pct}% ${ratio > 1 ? "above" : "below"} the estimate`;
  const inside = mp.low_80 != null && mp.high_80 != null
    && mp.actual_price >= mp.low_80 && mp.actual_price <= mp.high_80;
  return `${side}, ${inside ? "inside" : "outside"} the 80% range.`;
}

export default function ModelEstimate({ modelPrice }) {
  const mp = modelPrice;
  if (!mp || !mp.price) return null;
  return (
    <div className="panel" data-panel="model-estimate" data-sec="overview">
      <h4>
        MODEL ESTIMATE
        {mp.illustrative ? <span className="pv-badge" title={mp.note}>Illustrative</span> : null}
      </h4>
      <div className="pv-price">
        <span className="pv-label">Predicted before the sale</span>
        <b className="money">{dollars(mp.price)}</b>
        <p className="sub">80% range {dollars(mp.low_80)} – {dollars(mp.high_80)}</p>
      </div>
      <div className="pv-price">
        <span className="pv-label">Actual</span>
        <b className="money">{mp.sold && mp.actual_price ? dollars(mp.actual_price) : "RNA"}</b>
        <p className="sub">{verdict(mp)}</p>
      </div>
      <p className="sub">
        {mp.illustrative
          ? mp.note
          : `Trained only on sales through ${mp.trained_through ?? "the year before"}, using licensed data.`}
      </p>
    </div>
  );
}
