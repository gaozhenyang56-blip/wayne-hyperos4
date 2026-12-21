#!/usr/bin/env python3
"""Patch LKGeek 4.19.325 kernel source for Android 17 NetBpfLoad compatibility.

1. kernel/sys.c: spoof kernel release as 5.10.226 for bpfloader/netbpfload/netd
   (Android V+/17 requires 5.10.199+).
2. include/uapi/linux/btf.h & kernel/bpf/btf.c: backport BTF kinds 14..19
   (VAR, DATASEC, FLOAT, DECL_TAG, TYPE_TAG, ENUM64) and widen BTF_INFO_KIND
   mask from 0x0f to 0x1f so Android 17 libbpf/NetBpfLoad BTF_LOAD passes.
"""

from __future__ import annotations

import pathlib
import sys


def patch_sys_c(root: pathlib.Path) -> None:
    p = root / "kernel/sys.c"
    src = p.read_text(encoding="utf-8")
    if '"5.4.186"' not in src and '"5.10.186"' not in src and '"5.10.226"' not in src:
        raise SystemExit('Expected "5.4.186" / "5.10.186" not found in kernel/sys.c')
    src = src.replace('"5.4.186"', '"5.10.226"').replace('"5.10.186"', '"5.10.226"')
    p.write_text(src, encoding="utf-8")
    print("Patched kernel/sys.c BPF uname spoof -> 5.10.226")


def patch_btf_h(root: pathlib.Path) -> None:
    bh = root / "include/uapi/linux/btf.h"
    bh_src = bh.read_text(encoding="utf-8")

    # Widen BTF_INFO_KIND mask from 4-bit (0x0f) to 5-bit (0x1f) for kinds >= 16
    old_mask = "#define BTF_INFO_KIND(info)\t(((info) >> 24) & 0x0f)"
    new_mask = "#define BTF_INFO_KIND(info)\t(((info) >> 24) & 0x1f)"
    if old_mask in bh_src:
        bh_src = bh_src.replace(old_mask, new_mask, 1)

    old_kinds = (
        "#define BTF_KIND_FUNC_PROTO\t13\t/* Function Proto\t*/\n"
        "#define BTF_KIND_MAX\t\t13\n"
        "#define NR_BTF_KINDS\t\t14"
    )
    new_kinds = (
        "#define BTF_KIND_FUNC_PROTO\t13\t/* Function Proto\t*/\n"
        "#define BTF_KIND_VAR\t\t14\t/* Variable\t*/\n"
        "#define BTF_KIND_DATASEC\t15\t/* Section\t*/\n"
        "#define BTF_KIND_FLOAT\t\t16\t/* Floating point\t*/\n"
        "#define BTF_KIND_DECL_TAG\t17\t/* Decl Tag\t*/\n"
        "#define BTF_KIND_TYPE_TAG\t18\t/* Type Tag\t*/\n"
        "#define BTF_KIND_ENUM64\t\t19\t/* Enumeration up to 64-bit */\n"
        "#define BTF_KIND_MAX\t\t19\n"
        "#define NR_BTF_KINDS\t\t20"
    )
    if old_kinds not in bh_src:
        raise SystemExit("Expected BTF_KIND_MAX block not found in include/uapi/linux/btf.h")
    bh_src = bh_src.replace(old_kinds, new_kinds, 1)

    extra_structs = """
enum {
\tBTF_VAR_STATIC = 0,
\tBTF_VAR_GLOBAL_ALLOCATED = 1,
\tBTF_VAR_GLOBAL_EXTERN = 2,
};

struct btf_var {
\t__u32\tlinkage;
};

struct btf_var_secinfo {
\t__u32\ttype;
\t__u32\toffset;
\t__u32\tsize;
};

struct btf_decl_tag {
\t__s32\tcomponent_idx;
};

struct btf_enum64 {
\t__u32\tname_off;
\t__u32\tval_lo32;
\t__u32\tval_hi32;
};
#endif /* _UAPI__LINUX_BTF_H__ */"""

    end_guard = "#endif /* _UAPI__LINUX_BTF_H__ */"
    if end_guard not in bh_src:
        raise SystemExit("Expected end guard not found in include/uapi/linux/btf.h")
    bh_src = bh_src.replace(end_guard, extra_structs, 1)
    bh.write_text(bh_src, encoding="utf-8")
    print("Patched include/uapi/linux/btf.h with BTF kinds 14..19")


def patch_btf_c(root: pathlib.Path) -> None:
    bc = root / "kernel/bpf/btf.c"
    bc_src = bc.read_text(encoding="utf-8")

    old_str = '\t[BTF_KIND_FUNC_PROTO]\t= "FUNC_PROTO",\n};'
    new_str = (
        '\t[BTF_KIND_FUNC_PROTO]\t= "FUNC_PROTO",\n'
        '\t[BTF_KIND_VAR]\t\t= "VAR",\n'
        '\t[BTF_KIND_DATASEC]\t= "DATASEC",\n'
        '\t[BTF_KIND_FLOAT]\t= "FLOAT",\n'
        '\t[BTF_KIND_DECL_TAG]\t= "DECL_TAG",\n'
        '\t[BTF_KIND_TYPE_TAG]\t= "TYPE_TAG",\n'
        '\t[BTF_KIND_ENUM64]\t= "ENUM64",\n'
        "};"
    )
    if old_str not in bc_src:
        raise SystemExit("Expected btf_kind_str end not found in kernel/bpf/btf.c")
    bc_src = bc_src.replace(old_str, new_str, 1)

    extra_ops = """static s32 btf_var_check_meta(struct btf_verifier_env *env,
\t\t\t      const struct btf_type *t,
\t\t\t      u32 meta_left)
{
\tu32 meta_needed = sizeof(struct btf_var);
\tif (meta_left < meta_needed) {
\t\tbtf_verifier_log_basic(env, t, "meta_left:%u meta_needed:%u",
\t\t\t\t       meta_left, meta_needed);
\t\treturn -EINVAL;
\t}
\tif (btf_type_vlen(t) || btf_type_kflag(t)) {
\t\tbtf_verifier_log_type(env, t, "Invalid var vlen/kflag");
\t\treturn -EINVAL;
\t}
\tbtf_verifier_log_type(env, t, NULL);
\treturn meta_needed;
}

static struct btf_kind_operations var_ops = {
\t.check_meta = btf_var_check_meta,
\t.resolve = btf_df_resolve,
\t.check_member = btf_df_check_member,
\t.check_kflag_member = btf_df_check_kflag_member,
\t.log_details = btf_ref_type_log,
\t.seq_show = btf_df_seq_show,
};

static s32 btf_datasec_check_meta(struct btf_verifier_env *env,
\t\t\t\t  const struct btf_type *t,
\t\t\t\t  u32 meta_left)
{
\tu32 meta_needed = btf_type_vlen(t) * sizeof(struct btf_var_secinfo);
\tif (meta_left < meta_needed) {
\t\tbtf_verifier_log_basic(env, t, "meta_left:%u meta_needed:%u",
\t\t\t\t       meta_left, meta_needed);
\t\treturn -EINVAL;
\t}
\tif (btf_type_kflag(t)) {
\t\tbtf_verifier_log_type(env, t, "Invalid datasec kflag");
\t\treturn -EINVAL;
\t}
\tbtf_verifier_log_type(env, t, NULL);
\treturn meta_needed;
}

static struct btf_kind_operations datasec_ops = {
\t.check_meta = btf_datasec_check_meta,
\t.resolve = btf_df_resolve,
\t.check_member = btf_df_check_member,
\t.check_kflag_member = btf_df_check_kflag_member,
\t.log_details = btf_ref_type_log,
\t.seq_show = btf_df_seq_show,
};

static s32 btf_float_check_meta(struct btf_verifier_env *env,
\t\t\t\tconst struct btf_type *t,
\t\t\t\tu32 meta_left)
{
\tif (btf_type_vlen(t) || btf_type_kflag(t)) {
\t\tbtf_verifier_log_type(env, t, "Invalid float vlen/kflag");
\t\treturn -EINVAL;
\t}
\tbtf_verifier_log_type(env, t, NULL);
\treturn 0;
}

static struct btf_kind_operations float_ops = {
\t.check_meta = btf_float_check_meta,
\t.resolve = btf_df_resolve,
\t.check_member = btf_df_check_member,
\t.check_kflag_member = btf_df_check_kflag_member,
\t.log_details = btf_ref_type_log,
\t.seq_show = btf_df_seq_show,
};

static s32 btf_decl_tag_check_meta(struct btf_verifier_env *env,
\t\t\t\t   const struct btf_type *t,
\t\t\t\t   u32 meta_left)
{
\tu32 meta_needed = sizeof(struct btf_decl_tag);
\tif (meta_left < meta_needed) {
\t\tbtf_verifier_log_basic(env, t, "meta_left:%u meta_needed:%u",
\t\t\t\t       meta_left, meta_needed);
\t\treturn -EINVAL;
\t}
\tif (btf_type_vlen(t) || btf_type_kflag(t)) {
\t\tbtf_verifier_log_type(env, t, "Invalid decl_tag vlen/kflag");
\t\treturn -EINVAL;
\t}
\tbtf_verifier_log_type(env, t, NULL);
\treturn meta_needed;
}

static struct btf_kind_operations decl_tag_ops = {
\t.check_meta = btf_decl_tag_check_meta,
\t.resolve = btf_df_resolve,
\t.check_member = btf_df_check_member,
\t.check_kflag_member = btf_df_check_kflag_member,
\t.log_details = btf_ref_type_log,
\t.seq_show = btf_df_seq_show,
};

static s32 btf_type_tag_check_meta(struct btf_verifier_env *env,
\t\t\t\t   const struct btf_type *t,
\t\t\t\t   u32 meta_left)
{
\tif (btf_type_vlen(t) || btf_type_kflag(t)) {
\t\tbtf_verifier_log_type(env, t, "Invalid type_tag vlen/kflag");
\t\treturn -EINVAL;
\t}
\tbtf_verifier_log_type(env, t, NULL);
\treturn 0;
}

static struct btf_kind_operations type_tag_ops = {
\t.check_meta = btf_type_tag_check_meta,
\t.resolve = btf_df_resolve,
\t.check_member = btf_df_check_member,
\t.check_kflag_member = btf_df_check_kflag_member,
\t.log_details = btf_ref_type_log,
\t.seq_show = btf_df_seq_show,
};

static s32 btf_enum64_check_meta(struct btf_verifier_env *env,
\t\t\t\t const struct btf_type *t,
\t\t\t\t u32 meta_left)
{
\tu32 meta_needed = btf_type_vlen(t) * sizeof(struct btf_enum64);
\tif (meta_left < meta_needed) {
\t\tbtf_verifier_log_basic(env, t, "meta_left:%u meta_needed:%u",
\t\t\t\t       meta_left, meta_needed);
\t\treturn -EINVAL;
\t}
\tbtf_verifier_log_type(env, t, NULL);
\treturn meta_needed;
}

static struct btf_kind_operations enum64_ops = {
\t.check_meta = btf_enum64_check_meta,
\t.resolve = btf_df_resolve,
\t.check_member = btf_df_check_member,
\t.check_kflag_member = btf_df_check_kflag_member,
\t.log_details = btf_ref_type_log,
\t.seq_show = btf_df_seq_show,
};

static const struct btf_kind_operations * const kind_ops[NR_BTF_KINDS] = {"""

    old_kops = "static const struct btf_kind_operations * const kind_ops[NR_BTF_KINDS] = {"
    if old_kops not in bc_src:
        raise SystemExit("Expected kind_ops definition not found in kernel/bpf/btf.c")
    bc_src = bc_src.replace(old_kops, extra_ops, 1)

    old_kops_end = "\t[BTF_KIND_FUNC_PROTO] = &func_proto_ops,\n};"
    new_kops_end = (
        "\t[BTF_KIND_FUNC_PROTO] = &func_proto_ops,\n"
        "\t[BTF_KIND_VAR] = &var_ops,\n"
        "\t[BTF_KIND_DATASEC] = &datasec_ops,\n"
        "\t[BTF_KIND_FLOAT] = &float_ops,\n"
        "\t[BTF_KIND_DECL_TAG] = &decl_tag_ops,\n"
        "\t[BTF_KIND_TYPE_TAG] = &type_tag_ops,\n"
        "\t[BTF_KIND_ENUM64] = &enum64_ops,\n"
        "};"
    )
    if old_kops_end not in bc_src:
        raise SystemExit("Expected kind_ops end not found in kernel/bpf/btf.c")
    bc_src = bc_src.replace(old_kops_end, new_kops_end, 1)

    bc.write_text(bc_src, encoding="utf-8")
    print("Patched kernel/bpf/btf.c with BTF kinds 14..19 ops")


def patch_smb_15w_cap(root: pathlib.Path) -> None:
    p = root / "drivers/power/supply/qcom/smb-lib.c"
    src = p.read_text(encoding="utf-8")
    target = (
        "int smblib_set_charge_param(struct smb_charger *chg,\n"
        "\t\t\t    struct smb_chg_param *param, int val_u)\n"
        "{\n"
        "\tint rc = 0;\n"
        "\tu8 val_raw;\n"
    )
    repl = (
        target
        + "\n\t/* wayne hardware safety: cap FCC at 3.2A (~15W peak input) to protect PM660 inductor */\n"
        + "\tif (param == &chg->param.fcc && val_u > 3200000)\n"
        + "\t\tval_u = 3200000;\n"
    )
    if target not in src:
        raise SystemExit("Expected smblib_set_charge_param header not found in smb-lib.c")
    p.write_text(src.replace(target, repl, 1), encoding="utf-8")
    print("Patched drivers/power/supply/qcom/smb-lib.c with 3.2A (~15W) FCC hard cap")


def patch_nf_log_makefile(root: pathlib.Path) -> None:
    p = root / "net/netfilter/Makefile"
    src = p.read_text(encoding="utf-8")
    old = "netfilter-$(CONFIG_DEBUG_KERNEL) += nf_log.o"
    new = "netfilter-y += nf_log.o"
    if old in src:
        p.write_text(src.replace(old, new, 1), encoding="utf-8")
        print("Patched net/netfilter/Makefile to always link nf_log.o for NFLOG")
    for rel in ("include/net/netfilter/nf_log.h", "net/netfilter/nf_internals.h"):
        hp = root / rel
        hsrc = hp.read_text(encoding="utf-8")
        if "#ifdef CONFIG_DEBUG_KERNEL" in hsrc:
            hp.write_text(hsrc.replace("#ifdef CONFIG_DEBUG_KERNEL", "#if 1", 1), encoding="utf-8")
            print(f"Patched {rel} to expose nf_log declarations without CONFIG_DEBUG_KERNEL")


def patch_modem_sfr_smem421(root: pathlib.Path) -> None:
    p = root / "drivers/soc/qcom/pil-q6v5-mss.c"
    src = p.read_text(encoding="utf-8")
    target = (
        "\tif (drv->q6->smem_id == -1)\n"
        "\t\treturn;\n"
        "\n"
        "\tsmem_reason = qcom_smem_get(QCOM_SMEM_HOST_ANY, drv->q6->smem_id,\n"
        "\t\t\t\t\t\t\t\t&size);"
    )
    repl = (
        "\t/* wayne diag: fallback to SDM660 SMEM_SSR_REASON_MSS0 (421) when DT omits smem_id */\n"
        "\tsmem_reason = qcom_smem_get(QCOM_SMEM_HOST_ANY,\n"
        "\t\t\t(drv->q6->smem_id == -1) ? 421 : drv->q6->smem_id,\n"
        "\t\t\t&size);"
    )
    if target not in src:
        raise SystemExit("Expected log_modem_sfr smem_id block not found in pil-q6v5-mss.c")
    p.write_text(src.replace(target, repl, 1), encoding="utf-8")
    print("Patched drivers/soc/qcom/pil-q6v5-mss.c to log SMEM 421 modem SFR")


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(f"Usage: {sys.argv[0]} <kernel_src_dir>")
    root = pathlib.Path(sys.argv[1])
    patch_sys_c(root)
    patch_btf_h(root)
    patch_btf_c(root)
    patch_smb_15w_cap(root)
    patch_nf_log_makefile(root)
    patch_modem_sfr_smem421(root)


if __name__ == "__main__":
    main()
