(* Authored fixture (Rungstone). Pattern seen in real TwinCAT code: two function blocks each take an axis
   structure by VAR_IN_OUT under the same name. One reads stStage.Axis.Status.Error; the other runs MC_Power
   and never reads its error. The same name in another block does not establish the same axis. *)
FUNCTION_BLOCK FB_StageStatus
VAR_IN_OUT
    stStage : ST_Stage;
END_VAR
VAR_OUTPUT
    bFault : BOOL;
END_VAR
bFault := stStage.Axis.Status.Error;
END_FUNCTION_BLOCK

FUNCTION_BLOCK FB_StageEnable
VAR_IN_OUT
    stStage : ST_Stage;
END_VAR
VAR
    mcPower : MC_Power;
    bEnable : BOOL;
END_VAR
mcPower(Axis := stStage.Axis, Enable := bEnable, Enable_Positive := bEnable, Enable_Negative := bEnable);
END_FUNCTION_BLOCK
