// tests/moe.test.mjs - MoE 权重：路由推理、权重校验与池内加载
import test from 'node:test';
import assert from 'node:assert/strict';
import { FEATURE_NAMES, FEATURE_SIZE } from '../sim/hb-env.mjs';
import { validateAiPolicy, policyLogits } from '../ai.mjs';

const TRAIT_IDS = ['ironwall', 'guard', 'graze', 'arcane', 'frenzy', 'grace', 'deadly'];
const HERO_TRAITS = [
  ['圣骑士', 'guard'],
  ['游侠', 'graze'],
  ['法师', 'arcane'],
  ['狂战士', 'frenzy'],
  ['牧师', 'grace'],
  ['刺客', 'deadly'],
  ['战士', 'ironwall'],
];

/** 构造一个可预测的 MoE 权重：第 h 个专家的动作 logits 全为 h+1，value 恒为 0.5 */
function makePolicy() {
  const traitColumns = TRAIT_IDS.map((trait) => FEATURE_NAMES.indexOf(`self_trait_${trait}`));
  const experts = HERO_TRAITS.map(([hero, trait], index) => ({
    hero,
    trait,
    hidden: { weight: [[1]], bias: [0] },
    action: {
      weight: Array.from({ length: 5 }, () => Array.from({ length: 1 }, () => index + 1)),
      bias: Array.from({ length: 5 }, () => index + 1),
    },
    buy: {
      weight: Array.from({ length: 10 }, () => Array.from({ length: 1 }, () => index + 1)),
      bias: Array.from({ length: 10 }, () => index + 1),
    },
  }));
  return {
    version: 1,
    id: 'moe-test',
    label: 'moe-test',
    description: '',
    format: 'herobattle-policy-v1',
    feature_names: [...FEATURE_NAMES],
    actions: ['attack', 'skill', 'pray', 'heal', 'block'],
    items: ['匕首', '布甲', '长剑', '铁甲', '命运圣剑', '巨斧', '泰坦之心', '荆棘护盾', '板甲'],
    architecture: {
      arch: 'moe',
      input: FEATURE_SIZE,
      hidden_sizes: [1],
      activation: 'tanh',
      action_outputs: 5,
      buy_outputs: 10,
      expert_hidden: 1,
      trait_ids: TRAIT_IDS,
      trait_columns: traitColumns,
    },
    trunk: [
      {
        weight: [Array.from({ length: FEATURE_SIZE }, (_, i) => (i === 0 ? 1 : 0))],
        bias: [0],
      },
    ],
    experts,
    heads: { value: { weight: [[0.5]], bias: [0] } },
    inference: { temperature: 1.0, random_action_rate: 0, random_buy_rate: 0, buy_none_index: 0 },
  };
}

function featuresForHero(heroIndex) {
  const features = new Array(FEATURE_SIZE).fill(0);
  features[FEATURE_NAMES.indexOf(`self_trait_${HERO_TRAITS[heroIndex][1]}`)] = 1;
  features[0] = 0.5;
  return features;
}

test('MoE：按 self_trait one-hot 路由到对应英雄专家', () => {
  const policy = makePolicy();
  assert.equal(validateAiPolicy(policy), true);
  for (let index = 0; index < HERO_TRAITS.length; index++) {
    const out = policyLogits(policy, featuresForHero(index));
    // 主干输出 tanh(0.5)，专家隐藏层再 tanh 一次，行动头输出 = (index+1) * 隐藏值 + (index+1)
    const trunkOut = Math.tanh(0.5);
    const expertValue = (index + 1) * Math.tanh(trunkOut) + (index + 1);
    assert.ok(Math.abs(out.action[0] - expertValue) < 1e-9, `${HERO_TRAITS[index][0]} 路由错误`);
    assert.ok(Math.abs(out.buy[0] - expertValue) < 1e-9);
    assert.ok(Math.abs(out.value - 0.5 * trunkOut) < 1e-9);
  }
});

test('MoE：不同英雄走不同专家，行动分布可区分', () => {
  const policy = makePolicy();
  const first = policyLogits(policy, featuresForHero(0)).action[0];
  const second = policyLogits(policy, featuresForHero(1)).action[0];
  assert.notEqual(first, second);
});

test('MoE：权重结构损坏时校验报错', () => {
  const policy = makePolicy();
  const broken = JSON.parse(JSON.stringify(policy));
  broken.experts[0].action.weight = [[1, 2]];
  assert.throws(() => validateAiPolicy(broken), /维度错误/);

  const missing = JSON.parse(JSON.stringify(policy));
  missing.experts = [];
  assert.throws(() => validateAiPolicy(missing), /缺少 MoE 专家/);

  const mismatch = JSON.parse(JSON.stringify(policy));
  mismatch.architecture.trait_ids = TRAIT_IDS.slice(0, 3);
  assert.throws(() => validateAiPolicy(mismatch), /trait_ids 与专家数量不一致/);
});
